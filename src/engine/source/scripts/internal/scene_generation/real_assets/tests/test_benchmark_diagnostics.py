import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


class PersistedBenchmarkTests(unittest.TestCase):
    def test_failed_missing_and_material_seed_evidence_are_retained(self):
        path = Path(__file__).resolve().parents[1] / 'diagnostics/benchmark_report.py'
        spec = importlib.util.spec_from_file_location('diagnostic_benchmark', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scene = root / 'fullhome_asset_v16_000'
            scene.mkdir()
            (root / 'run_report.json').write_text(json.dumps({
                'configuration': {'scene_count': 2, 'seed': 42, 'material_seed': 7},
                'scenes': [{'scene_id': scene.name, 'seed': 42, 'passed': False,
                            'elapsed_s': 3, 'stages': []}]}))
            (scene / 'structural_material_manifest.json').write_text(json.dumps({
                'seed': 7, 'roles': {'interior_wall': {'material_id': 'linen',
                                                     'family_id': 'linen', 'channels': {}}}}))
            (scene / 'semantic_binding_audit.json').write_text(json.dumps({'passed': False, 'failed_count': 2}))
            report = module.analyze_run(root, legacy_replay=False)
            self.assertEqual(len(report['persisted_acceptance_evidence']), 2)
            self.assertEqual(report['counts']['failed_started_scenes'], 1)
            self.assertEqual(report['counts']['unstarted_scenes'], 1)
            self.assertEqual(report['persisted_acceptance_evidence'][0]['semantic_category_status'], 'failed')
            self.assertEqual(report['persisted_acceptance_evidence'][1]['semantic_category_status'], 'missing')
            self.assertEqual(report['material_seed_variation']['distinct_recorded_material_seeds'], 1)
            self.assertEqual(report['fixed_annotation_diversity_credit']['additional_random_seed_variation_credit'], 0)
            output = module.write_outputs(report, root / 'summary')
            self.assertTrue(output.is_file())
            self.assertTrue((root / 'summary_acceptance.csv').is_file())


if __name__ == '__main__':
    unittest.main()
