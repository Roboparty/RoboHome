import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from prepare_task_runtime import prepare_runtime


class ExternalRuntimeConfigurationTests(unittest.TestCase):
    def test_prepare_uses_supplied_pool_receipt_without_synthesizing_data(self):
        accepted_keys = {
            'prepared_asset_pool', 'supplemental_prepared_pool', 'usage_ledger',
            'rplan_seeds', 'asset_bundle', 'generation_mode', 'scene_count',
            'candidate_selection_policy', 'task_entity_policy', 'task_prompt',
            'task_prompt_file', 'task_selection_response',
            'task_selection_response_sha256',
            'blender', 'library_root', 'annotation_index',
        }
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {}, clear=False):
            root = Path(temporary)
            engine = root / 'engine'
            case = engine / 'runs/case'
            rootfs = root / 'rootfs'
            rootfs.mkdir()
            template = root / 'runtime.json'
            template.write_text(json.dumps({
                'generation_mode': 'legacy',
                'blender': str(root / 'blender'),
                'library_root': str(root / 'assets'),
                'annotation_index': str(root / 'annotations.sqlite3'),
            }))
            pool = root / 'prepared_assets.sqlite3'
            pool.write_bytes(b'authenticated prepared pool')
            pool_receipt = pool.with_suffix('.receipt.json')
            pool_receipt.write_text(json.dumps({
                'schema': 'rhg.prepared_asset_pool.v2',
                'sha256': hashlib.sha256(pool.read_bytes()).hexdigest(),
            }))
            collision = root / 'collision.json'
            collision.write_text('{}')
            native = SimpleNamespace(DEFAULTS=accepted_keys, PATH_KEYS=set())

            with patch('prepare_task_runtime._native', return_value=native), \
                    patch('prepare_task_runtime._qualification_preflight',
                          return_value={'passed': True}):
                runtime = prepare_runtime(
                    engine, case, rootfs, runtime_template=template,
                    prepared_asset_pool=pool, collision_frame_mappings=collision)

            self.assertEqual(runtime['prepared_asset_pool'], str(pool.resolve()))
            self.assertIsNone(runtime['supplemental_prepared_pool'])
            prep = json.loads((case / 'runtime-prep.json').read_text())
            self.assertEqual(prep['pool_identities'][0]['sha256'],
                             hashlib.sha256(pool.read_bytes()).hexdigest())
            self.assertNotIn('main_receipt_recovery', prep)
            self.assertEqual(pool_receipt.read_text(), json.dumps({
                'schema': 'rhg.prepared_asset_pool.v2',
                'sha256': hashlib.sha256(pool.read_bytes()).hexdigest(),
            }))

    def test_missing_runtime_template_fails_with_configuration_guidance(self):
        native = SimpleNamespace(DEFAULTS=set(), PATH_KEYS=set())
        with tempfile.TemporaryDirectory() as temporary, \
                patch('prepare_task_runtime._native', return_value=native), \
                patch.dict(os.environ, {}, clear=True):
            root = Path(temporary)
            with self.assertRaisesRegex(ValueError, 'RHG_RUNTIME_TEMPLATE'):
                prepare_runtime(root / 'engine', root / 'engine/runs/case', root)


if __name__ == '__main__':
    unittest.main()
