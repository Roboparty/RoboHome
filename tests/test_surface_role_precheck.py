"""Regression: no Blender, GPU, or asset mutation."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

ROOT = (Path(__file__).resolve().parents[1] / 'src')
sys.path.insert(0, str(ROOT/'engine/source/scripts/internal/scene_generation/real_assets'))
import native_layout_cache_extension as target
from dynamic_selection import _layout_evidence_gaps


class SurfaceRolePrecheckTests(unittest.TestCase):
    def decide(self, roles, needs=None, hashes=None):
        return target._unsupported_surface_parents(
            {'k': {'asset_id': 'cabinet1', 'catalog_roles': roles}},
            {'k': ['floor_body', 'surface', 'obstacles'] if needs is None else needs},
            target._SURFACE_PRODUCER_POLICY if hashes is None else hashes)

    def test_cabinet_proves_surface_and_obstacles_only(self):
        found = self.decide(['cabinet'])
        self.assertEqual(found['k']['missing'], ['surface', 'obstacles'])
        self.assertNotIn('floor_body', found['k']['missing'])

    def test_every_supported_role_defers_to_measured_geometry(self):
        for role in target._SURFACE_CAPTURE_ROLES:
            with self.subTest(role=role):
                self.assertEqual(self.decide(['cabinet', role]), {})

    def test_existing_surface_preserved_even_for_cabinet(self):
        self.assertEqual(self.decide(['cabinet'], ['floor_body', 'obstacles']), {})

    def test_non_parent_cabinet_floor_only_preserved(self):
        self.assertEqual(self.decide(['cabinet'], ['floor_body']), {})

    def test_unknown_and_malformed_roles_defer(self):
        for roles in (None, [], '', 'cabinet', [None], [''], [1]):
            with self.subTest(roles=roles):
                self.assertEqual(self.decide(roles), {})

    def test_changed_or_missing_producer_defers(self):
        for name in target._SURFACE_PRODUCER_POLICY:
            changed = dict(target._SURFACE_PRODUCER_POLICY, **{name: 'changed'})
            self.assertEqual(self.decide(['cabinet'], hashes=changed), {})
        self.assertEqual(self.decide(['cabinet'], hashes={}), {})

    def test_real_producer_files_match_guard(self):
        for name, expected in target._SURFACE_PRODUCER_POLICY.items():
            self.assertEqual(hashlib.sha256((ROOT/'engine/source/scripts'/name).read_bytes()).hexdigest(), expected)

    def test_existing_controller_recognizes_proven_gap(self):
        blocked = self.decide(['cabinet'])
        errors = [{'error_type': 'ValueError', 'error': 'native_consumer_closure_incomplete: ' +
                   json.dumps({k: v['missing'] for k,v in blocked.items()})}]
        self.assertEqual(_layout_evidence_gaps({'errors': errors}), {'k': ['surface', 'obstacles']})

    def exercise_ensure(self, *, roles=None, source_bad=False, existing=False,
                        changed_producer=False, disable=False, dependency_missing=False):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            source=root/'source'
            code=source/'scripts/internal/scene_generation/real_assets'
            code.mkdir(parents=True)
            for name in target._SURFACE_PRODUCER_POLICY:
                (source/'scripts'/name).write_bytes((ROOT/'engine/source/scripts'/name).read_bytes())
            if changed_producer:
                with (source/'scripts/capture_pool_surfaces.py').open('a') as stream:
                    stream.write('\n# alternate producer\n')
            for name in ('probe_floor_body_geometry.py','probe_support_obstacles.py'):
                (code/name).write_text('# never executed')
            asset=root/'asset.glb'; asset.write_bytes(b'fixture source')
            digest=target._sha(asset)
            candidate=dict(asset_id='cabinet1', asset_sha256='bad' if source_bad else digest,
                           runtime_sha256=digest, canonical_path=str(asset), runtime_path=str(asset),
                           canonical_transform={}, catalog_roles=['cabinet'] if roles is None else roles)
            if dependency_missing:
                candidate['source_dependency_sha256']={str(root/'missing'):digest}
            pool=root/'pool.sqlite3';pool.write_bytes(b'mocked SQLite adapter')
            pool.with_suffix('.receipt.json').write_text('{}')
            surfaces_path=root/'surfaces.json'
            surfaces_path.write_text(json.dumps({'schema':'rhg.prepared_support_surfaces.v1','sources':[]}))
            floor_path=root/'floor.json'
            floor_path.write_text(json.dumps({'schema':'rhg.floor_body_mesh_index.v3','sources':[],'support_obstacle_sources':[]}))
            runtime=dict(prepared_asset_pool=str(pool), prepared_support_surfaces=str(surfaces_path),
                         prepared_floor_body_geometry=str(floor_path), python=sys.executable,
                         layout_surface_role_precheck=not disable)
            request=dict(furniture=[dict(entity_id='counter',asset_id='cabinet1')],
                         entities=[dict(entity_id='counter'),dict(entity_id='cup',supported_by_entity_id='counter')])
            native=SimpleNamespace(root=source,code=code,validate_row=Mock())
            rows=[('k','cabinet1',json.dumps(candidate),'{}','{}')]
            surfaces={'k':{'identity':target._identity(candidate)}} if existing else {}
            output=root/'out';output.mkdir()
            with patch.dict('os.environ', {}, clear=False), \
                 patch.object(target,'_native_context',return_value=native), \
                 patch.object(target,'_checked_pool',return_value={}), \
                 patch.object(target,'_rows',return_value=rows), \
                 patch.object(target,'_consumer_records',return_value=(surfaces,{})), \
                 patch.object(target,'_run',side_effect=RuntimeError('producer infrastructure sentinel')) as producer:
                try:
                    target._ensure(runtime,request,output)
                except Exception as error:
                    return type(error).__name__,str(error),producer.call_count,(output/'surface_role_precheck.json').exists()
                self.fail('expected either measured producer sentinel or explicit evidence gap')

    def test_actual_ensure_skips_producer_for_proven_gap(self):
        typ,message,calls,audit=self.exercise_ensure()
        self.assertEqual(typ,'ValueError')
        self.assertIn('native_consumer_closure_incomplete:',message)
        self.assertEqual(calls,0); self.assertTrue(audit)

    def test_corrupt_source_remains_integrity_failure(self):
        typ,message,calls,audit=self.exercise_ensure(source_bad=True)
        self.assertIn('prepared_source_changed:',message)
        self.assertEqual(calls,0); self.assertFalse(audit)

    def test_missing_dependency_remains_infrastructure_failure(self):
        typ,message,calls,audit=self.exercise_ensure(dependency_missing=True)
        self.assertEqual(typ,'FileNotFoundError')
        self.assertEqual(calls,0);self.assertFalse(audit)

    def test_supported_asset_still_runs_producer_and_preserves_error(self):
        typ,message,calls,audit=self.exercise_ensure(roles=['kitchen_counter'])
        self.assertEqual(message,'producer infrastructure sentinel');self.assertEqual(calls,1)

    def test_existing_evidence_still_runs_for_other_missing_parts(self):
        typ,message,calls,audit=self.exercise_ensure(existing=True)
        self.assertEqual(message,'producer infrastructure sentinel');self.assertEqual(calls,1)

    def test_changed_producer_version_still_runs(self):
        typ,message,calls,audit=self.exercise_ensure(changed_producer=True)
        self.assertEqual(message,'producer infrastructure sentinel');self.assertEqual(calls,1)

    def test_disabled_optimization_still_runs(self):
        typ,message,calls,audit=self.exercise_ensure(disable=True)
        self.assertEqual(message,'producer infrastructure sentinel');self.assertEqual(calls,1)

if __name__ == '__main__':
    unittest.main()
