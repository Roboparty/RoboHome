"""Compare public prepare artifacts with the original copy/stat operations.

Infrastructure (Blender, YAML profile, native activation) is injected; actual
selection, pool reuse, session caching and public JSON persistence run twice.
Clocks are fixed so timing diagnostics can also be compared without omissions.
"""
import contextlib
import copy
import importlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import types
import unittest
from unittest.mock import patch

import dynamic_selection
import selection_session_cache as cache
import style_candidate_pools as pools
from test_dynamic_selection import fixture, discovery
from test_prepare_cpu_copy import legacy_pool_reuse


class LegacyPool(pools.CandidatePoolSession):
    def __call__(self, index, needs, **kwargs):
        reuse = self.report is not None and all(
            n.get('asset_id') == self.initial[n['entity_id']].get('asset_id') for n in needs)
        result = super().__call__(index, needs, **kwargs)
        if reuse and result['status'] == 'ok':
            return legacy_pool_reuse(self.report, needs, kwargs.get('exclude_asset_ids', ()))
        return result


def legacy_stamp(path):
    path = Path(path)
    try:
        st = path.stat()
        return (str(path.resolve()), st.st_dev, st.st_ino, st.st_size,
                st.st_mtime_ns, st.st_ctime_ns)
    except FileNotFoundError:
        return (str(path.absolute()), 'missing')


class PrepareArtifactEqualityTests(unittest.TestCase):
    def run_prepare(self, case, legacy=False):
        import task_scene_pipeline as pipeline
        request, spec, catalog = fixture()
        request['task_text'] = 'A fixture home'
        spec.update(seed=42, entities=request['entities'], tasks=[], constraints={})
        result_holder = []
        pair_memos = []
        actual_domains = dynamic_selection.prepare_dynamic_domains
        with contextlib.ExitStack() as stack:
            def mock(module, name, **kwargs):
                return stack.enter_context(patch.object(importlib.import_module(module), name, **kwargs))
            stack.enter_context(patch('time.monotonic', return_value=10.0))
            stack.enter_context(patch('time.perf_counter', return_value=10.0))
            # Parsing is outside this test: provide a deterministic profile with
            # no dependency on whether PyYAML is installed on the test host.
            yaml = types.ModuleType('yaml')
            yaml.safe_load = lambda text: {'robots': {'g1': {}}}
            stack.enter_context(patch.dict('sys.modules', yaml=yaml))
            mock('generation_dependencies', 'validate_generation_dependencies', return_value={})
            stack.enter_context(patch.object(pipeline, 'parse_text_scene', return_value=copy.deepcopy(spec)))
            stack.enter_context(patch.object(pipeline, 'compile_native_inputs', return_value={'request': request}))
            stack.enter_context(patch.object(pipeline, 'configure_scene', side_effect=lambda s, *a: s))
            stack.enter_context(patch.object(pipeline, 'preferred_task_anchors', side_effect=lambda r, *a: r))
            mock('scene_input', 'parse_text_requirements', return_value={})
            mock('scene_input', 'plan_matches_requirements', return_value=True)
            for module, name in [('furnishing_adapter', 'align_to_shell'),
                                 ('furnishing_adapter', 'restore_furnishing_fields'),
                                 ('full_furnishing', 'enrich_furnishing'),
                                 ('appearance_requirements', 'apply_appearance_requirements'),
                                 ('full_furnishing_layout', 'furnished_anchors'),
                                 ('living_seating_zone', 'declare_seating_zone')]:
                mock(module, name, side_effect=lambda first, *a, **kw: first)
            mock('prepare_task_runtime', 'prepare_runtime',
                 return_value={'annotation_index': str(case / 'index'), 'blender': 'fixture'})
            mock('artifact_runtime', 'configure_artifact_reuse', return_value=None)
            mock('style_sources', 'resolve_appearance_index', return_value=None)
            if legacy:
                stack.enter_context(patch.object(cache, '_stamp', side_effect=legacy_stamp))

            def domains(runtime, original, scene_spec, folder, **kwargs):
                session = cache.SelectionSession()
                pool = (LegacyPool if legacy else pools.CandidatePoolSession)(
                    lambda *a, **k: discovery(ids=('new', 'old'), hits=('new', 'old')))
                def bind(rt, intent):
                    out = copy.deepcopy(intent)
                    out['furniture'][0].update(candidate_asset_ids=['new', 'old'],
                                               candidate_record_ids=['new', 'old'])
                    return out, {'passed': True}
                def close(rt, inventory, path):
                    if 'new' in inventory['furniture'][0]['candidate_record_ids']:
                        raise ValueError('native_consumer_closure_incomplete: ' + json.dumps({'new': ['surface']}))
                    return {}, {'passed': True}
                def pairs(rt, inventory, cat, **kw):
                    pair_memos.append(kw.get('pair_memo'))
                    return [], {'pairs': [], 'relations': []}
                with patch('support_selection_progress.measured_pair_blocks', side_effect=pairs):
                    result = actual_domains(runtime, original, scene_spec, folder, seed=42,
                        retrieve=pool, bind=lambda rt, req: session.bind(rt, req, bind),
                        load_catalog=lambda rt: session.prepared_catalog(rt, lambda _: catalog),
                        qualify=lambda *a: None, layout_cache_check=close, session=session)
                self.assertGreaterEqual(pool.stats['pool_reuses'], 1)
                self.assertEqual(len(result[2]['rounds']), 2)
                self.assertTrue(result[2]['passed'], result[2]['status'])
                result_holder.append(copy.deepcopy(result))
                return result
            mock('dynamic_selection', 'prepare_dynamic_domains', side_effect=domains)
            mock('task_asset_selection', 'prepared_catalog', return_value=(catalog, []))
            mock('selection_pipeline', 'optimize_selection',
                 side_effect=lambda r, *a, **k: (r, {'retrieval': {'errors': []}}))
            mock('furnishing_adapter', 'declare_shell_relations', side_effect=lambda *a: a[-1])
            mock('requested_shell', 'project', return_value=case / 'layout/fullhome_asset_v16_000')
            with contextlib.redirect_stdout(io.StringIO()):
                pipeline.prepare(case, case, seed=42)
        documents = {name: json.loads((case / name).read_text()) for name in (
            'dynamic_selection.json', 'candidate_domains.json', 'request.json', 'qualified_goal_request.json')}
        return result_holder[0], documents, pair_memos

    def test_prepare_return_and_all_four_artifacts_equal_original_copy_and_stamp(self):
        with tempfile.TemporaryDirectory() as td:
            case = Path(td)
            scene = case / 'layout/fullhome_asset_v16_000'
            scene.mkdir(parents=True)
            (scene / 'fullhome_asset_v16_000.blend').write_bytes(b'shell fixture')
            (scene / 'composition_manifest.runtime.json').write_text(json.dumps({
                'floor_plan': {'rooms': [{'room_id': 'living', 'room_type': 'living', 'bounds_m': [0, 0, 8, 6]}]}}))
            (case / 'runtime-prep.json').write_text(json.dumps({'environment': {'RHG_COLLISION_FRAME_MAPPINGS': {}}}))
            (case / 'scene_input.json').write_text(json.dumps({'description': 'A fixture home'}))
            (case / 'index').write_text('stable fixture')
            before, saved_before, _ = self.run_prepare(case, legacy=True)
            (case / 'chain_config.json').unlink()
            shutil.rmtree(case / 'dynamic_selection')
            after, saved_after, memos = self.run_prepare(case)
            self.assertEqual(after, before)
            for name in saved_before:
                with self.subTest(document=name):
                    self.assertEqual(saved_after[name], saved_before[name])
            self.assertTrue(memos)
            self.assertIsNotNone(memos[0], 'prepare must own its support memo')


if __name__ == '__main__':
    unittest.main()
