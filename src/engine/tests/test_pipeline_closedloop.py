import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engine import wholehouse_pipeline as pipeline


class DiagnosticContinuationTests(unittest.TestCase):
    def test_failure_trace_deduplicates_aliases_and_keeps_terminal_failure(self):
        issues = ['target_occluded']
        records = pipeline._failure_records({'visibility': {'issues': issues, 'errors': issues}},
            dict(status='wholehouse_audit_failed', error_type='RuntimeError', error='render failed',
                 native_status='output_contract_failed', generated_manifest_sha256='bound'))
        self.assertEqual(len(records), 3)
        self.assertEqual(records[0]['failure_type'], 'target_occluded')
        self.assertEqual({row['stage'] for row in records}, {'visibility', 'execution', 'native'})
        self.assertTrue(all(row['generated_manifest_sha256'] == 'bound' for row in records))

    def test_pending_geometry_still_runs_bound_room_and_visibility_audits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = {'scene_id': 'fixture', 'entities': [],
                        'floor_plan': {'rooms': [], 'doors': []}}
            for name, value in [('manifest.json', manifest), ('request.json', {}),
                                ('config.json', {'manifest': 'manifest.json',
                                                 'request': 'request.json'})]:
                (root / name).write_text(json.dumps(value))
            geometry = {'status': 'pending', 'complete': False}

            def native(config, output, **kwargs):
                output.mkdir()
                scene = output / 'generated.json'
                scene.write_text(json.dumps(manifest))
                return {'status': 'generation_completed_pending_geometry_review',
                        'generation_executed': True, 'output_contract_passed': False,
                        'native_contract_passed': True, 'inputs_unchanged': True,
                        'generated_manifest': str(scene), 'geometry_validation': geometry}

            ok = {'passed': True, 'issues': [], 'unknowns': []}
            with patch.object(pipeline, 'compile_room_program', return_value={}), \
                    patch.object(pipeline, 'compile_material_plan', return_value={}), \
                    patch.object(pipeline, 'build_visibility_plan', return_value={}), \
                    patch.object(pipeline, 'run_chain', side_effect=native), \
                    patch.object(pipeline, 'evaluate_room_program', return_value=dict(ok)) as room, \
                    patch.object(pipeline, '_visibility_evidence', return_value={}) as render, \
                    patch.object(pipeline, 'audit_visibility', return_value=dict(ok)):
                result = pipeline.run_wholehouse(root / 'config.json', root / 'output', execute=True)
            room.assert_called_once_with(manifest, {}, geometry_evidence=geometry)
            render.assert_called_once()
            self.assertTrue(result['diagnostic_only'])
            self.assertTrue(result['visibility_passed'])
            self.assertFalse(result['visual_qualified'])
            self.assertFalse(result['output_contract_passed'])
            self.assertFalse(result['wholehouse_evidence_complete'])
            self.assertEqual(result['status'], 'generation_completed_pending_geometry_review')


if __name__ == '__main__':
    unittest.main()
