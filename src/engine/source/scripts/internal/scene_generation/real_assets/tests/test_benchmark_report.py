
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))


class BenchmarkReportTests(unittest.TestCase):
    def test_bedroom_content_evidence_and_missing_scenes_are_reported(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'failed_scene').mkdir()
            group = {'role':'bed','bedroom_count':2,'distinct_assignment_count':1,'constraint_driven_reuse':True,
                     'shortages':[{'reason':'no_feasible_distinct_assignment'}],
                     'assigned_content_identities':{'master':'source_sha256:abc','guest':'source_sha256:abc'}}
            (root/'failed_scene/asset_binding_report.json').write_text(json.dumps({'within_scene_bedroom_diversity':{'identity_basis':'source_content','groups':[group]}}))
            report = module.bedroom_diversity_summary(root,['failed_scene','unstarted_scene'])
            self.assertEqual(report['constraint_driven_reuse_groups'],1)
            self.assertEqual(report['missing_evidence_scenes'],1)
            self.assertEqual(report['observations'][0]['distinct_assignment_count'],1)
            self.assertEqual(report['observations'][1]['status'],'missing_evidence')

    def module(self):
        spec = importlib.util.spec_from_file_location('benchmark_report', CODE / 'benchmark_report.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_nearest_rank_percentile_and_missing_values(self):
        module = self.module()
        self.assertEqual(module.percentile(list(range(1,11)), 95), 10)
        self.assertEqual(module.measurement_summary([1, 2, 3, None])['median_s'], 2)
        self.assertIsNone(module.measurement_summary([])['p95_s'])

    def test_failed_and_unstarted_scenes_remain_in_report_without_layout_allocation(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = {'configuration': {'scene_count': 3, 'seed': 10}, 'elapsed_s': 90,
                      'stages': [{'name': 'layout', 'passed': True, 'elapsed_s': 30}],
                      'scenes': [
                          {'scene_id': 'fullhome_asset_v16_000', 'passed': True, 'elapsed_s': 20,
                           'acceptance': {'structural_passed': True, 'visual_review_status': 'evidence_ready'},
                           'stages': [{'name': 'bind_0', 'elapsed_s': 2, 'passed': True},
                                      {'name': 'overview_render', 'elapsed_s': 10, 'startup_load_s': 3, 'post_load_s': 7, 'passed': True}]},
                          {'scene_id': 'fullhome_asset_v16_001', 'passed': False, 'elapsed_s': 15,
                           'status': 'visual_review_pending',
                           'acceptance': {'structural_passed': True, 'visual_review_status': 'visual_review_pending'},
                           'stages': [{'name': 'bind_0', 'elapsed_s': 2, 'passed': True},
                                      {'name': 'bind_1', 'elapsed_s': 2, 'passed': True},
                                      {'name': 'overview_render', 'elapsed_s': 10, 'startup_load_s': 2, 'post_load_s': 8, 'passed': False,
                                       'timeout_reason': 'deadline'}]}]}
            (root/'run_report.json').write_text(json.dumps(report))
            result = module.analyze_run(root, legacy_replay=False)
            self.assertEqual(result['counts']['requested_scenes'], 3)
            self.assertEqual(result['counts']['successful_scenes'], 1)
            self.assertEqual(result['counts']['visual_pending_scenes'], 1)
            self.assertEqual(result['counts']['unstarted_scenes'], 1)
            self.assertEqual(result['counts']['binding_retries'], 1)
            self.assertEqual(result['batch_stage_totals_s']['layout'], 30)
            self.assertIsNone(result['scenes'][2]['elapsed_excluding_batch_stages_s'])
            self.assertNotIn('layout_s', result['scenes'][0])

    def test_stage_reuse_and_source_preparation_are_separate_from_cache_claims(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = {'configuration': {'scene_count': 1}, 'elapsed_s': 5, 'resume': True,
                      'hash_cache': {'hits': 7, 'misses': 2},
                      'scenes': [{'scene_id': 'fullhome_asset_v16_000', 'elapsed_s': 4,
                                 'stages': [{'name': 'bind', 'status': 'reused', 'elapsed_s': 0, 'passed': True},
                                            {'name': 'prepare_sources', 'status': 'reused', 'elapsed_s': 0, 'passed': True},
                                            {'name': 'assemble', 'status': 'reused', 'elapsed_s': 0, 'passed': True}]}]}
            (root/'run_report.json').write_text(json.dumps(report))
            result = module.analyze_run(root, legacy_replay=False)
            self.assertEqual(result['counts']['reused_scene_stages'], 3)
            self.assertEqual(result['hash_cache']['hits'], 7)
            self.assertEqual(result['scenes'][0]['source_preparation_class'], 'stage_reused')

    def test_legacy_selector_keeps_deterministic_min_and_old_bonus(self):
        from diagnostics import legacy_binding_policy as legacy
        entity = {'entity_id': 'vase_slot', 'role': 'vase', 'dimensions_m': [1,1,1]}
        candidates = [{'asset_id': 'other:vase', 'category': 'vase', 'canonical_path': _fixture_path('real/vase'),
                       'dimensions_m': [1,1,1]},
                      {'asset_id': 'hssd:vase', 'category': 'vase', 'canonical_path': _fixture_path('real/hssd_vase'),
                       'dimensions_m': [.8,.8,.8]}]
        selected = legacy.choose_candidate(entity, candidates)[0]
        self.assertEqual(selected['asset_id'], 'hssd:vase')
        self.assertEqual(legacy.choose_candidate(entity, list(reversed(candidates)))[0]['asset_id'], 'hssd:vase')

    def test_actual_binding_and_legacy_replay_share_hashed_candidate_snapshot(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scene_id = 'fullhome_asset_v16_000'
            scene = root / scene_id
            baseline = root / '_layout' / scene_id
            scene.mkdir()
            baseline.mkdir(parents=True)
            entity = {'entity_id': 'vase_slot', 'role': 'vase', 'room_id': 'living', 'dimensions_m': [1,1,1]}
            candidates = [{'asset_id': 'other:vase', 'category': 'vase', 'canonical_path': _fixture_path('real/vase'), 'dimensions_m': [1,1,1]},
                          {'asset_id': 'hssd:vase', 'category': 'vase', 'canonical_path': _fixture_path('real/hssd_vase'), 'dimensions_m': [.8,.8,.8]}]
            snapshot = scene / '_candidate_snapshot.json'
            snapshot.write_text(json.dumps(candidates))
            (baseline / 'composition_manifest.runtime.json').write_text(json.dumps({'entities': [entity]}))
            (scene / 'composition_manifest.runtime.json').write_text(json.dumps({'entities': [dict(entity,asset_id='other:vase')]}))
            (scene / 'asset_binding_report.json').write_text(json.dumps({'entities': [{'entity_id': 'vase_slot', 'semantic_key': 'vase',
                'asset_id': 'other:vase', 'canonical_path': _fixture_path('real/vase'), 'selection': {'eligible_pool_size': 2}}]}))
            (root / 'run_report.json').write_text(json.dumps({'configuration': {'scene_count': 1},
                'scenes': [{'scene_id': scene_id, 'stages': [], 'passed': False}]}))
            result = module.analyze_run(root)
            replay = result['legacy_selection_comparison']['scenes'][0]
            self.assertEqual(replay['candidate_snapshot_sha256'], module.sha256(snapshot))
            self.assertEqual(replay['comparisons'][0]['legacy_asset_id'], 'hssd:vase')
            self.assertEqual(replay['comparisons'][0]['integrated_asset_id'], 'other:vase')
            self.assertEqual(result['role_selection_summary']['vase']['admission_status_distribution'], {'unknown': 1})
            self.assertEqual(result['role_selection_summary']['vase']['quality_numeric_supplied_count'], 0)
            module.write_outputs(result, root / 'benchmark_report')
            self.assertTrue((root / 'benchmark_report_stages.csv').is_file())
            self.assertTrue((root / 'benchmark_report_legacy_selection.csv').is_file())

    def test_matching_chairs_are_one_suite_decision(self):
        module = self.module()
        rows = [{'scene_id': 'scene1', 'room_id': 'dining', 'role': 'dining_chair', 'asset_id': 'chairA',
                 'eligible_pool_size': 3, 'quality_tier': 'A'} for _ in range(4)]
        rows += [{'scene_id': 'scene2', 'room_id': 'dining', 'role': 'dining_chair', 'asset_id': 'chairB',
                  'eligible_pool_size': 3, 'quality_tier': 'B'} for _ in range(4)]
        report = module.finalize_role_counts(rows)['dining_chair']
        self.assertEqual(report['slot_count'], 8)
        self.assertEqual(report['decision_use_counts'], {'chairA': 1, 'chairB': 1})
        self.assertEqual(report['quality_tiers'], {'A': 4, 'B': 4})


if __name__ == '__main__':
    unittest.main()
