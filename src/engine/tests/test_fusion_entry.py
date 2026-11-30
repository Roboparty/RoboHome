import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

from engine.wholehouse_pipeline import run_wholehouse


class FusionEntryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        manifest = dict(scene_id='fixture', floor_plan=dict(rooms=[dict(
            room_id='living', room_type='living', bounds_m=[0, 0, 5, 5])], doors=[]),
            entities=[dict(entity_id='table', role='side_table', room_id='living',
                asset_id='fixture', dimensions_m=[1, 1, 1], center_xy_m=[2, 2],
                yaw_deg=0, base_z_m=0)])
        request = dict(schema='rhg.scene_request.v1', mode='locked',
                       task_kind='scene_generation', task_text='Fixture only',
                       entities=copy.deepcopy(manifest['entities']),
                       furniture=[dict(entity_id='table', asset_id='fixture')])
        for name, value in [('manifest.json', manifest), ('request.json', request)]:
            (self.root/name).write_text(json.dumps(value))
        self.config = dict(schema='rhg.frontier-chain-config.v1',
                           manifest='manifest.json', request='request.json')

    def run_case(self, execute=False):
        path = self.root/'config.json'
        path.write_text(json.dumps(self.config))
        before = path.read_bytes()
        result = run_wholehouse(path, self.root/'output', execute=execute)
        self.assertEqual(path.read_bytes(), before)
        return result

    def test_main_entry_enables_saved_geometry_and_resolves_paths(self):
        result = self.run_case()
        self.assertTrue(result['geometry_requested'])
        effective = json.loads((self.root/'output/effective_config.json').read_text())
        self.assertTrue(effective['geometry_validation']['enabled'])
        self.assertEqual(effective['manifest'], str((self.root/'manifest.json').resolve()))
        self.assertFalse(result['geometry_passed'])

    def test_explicit_opt_out_is_visible_and_never_geometry_qualified(self):
        self.config['geometry_validation'] = dict(enabled=False)
        result = self.run_case()
        self.assertFalse(result['geometry_requested'])
        self.assertTrue(result['geometry_disabled'])
        self.assertFalse(result['geometry_passed'])

    def test_missing_saved_scene_cannot_pass_default_generation(self):
        self.config['generation'] = dict(command=[sys.executable, '-c',
            'import shutil,sys; shutil.copyfile(sys.argv[1],sys.argv[2])',
            '{manifest}', '{attempt_dir}/generated.json'],
            manifest_output='generated.json', timeout_s=5)
        result = self.run_case(True)
        self.assertTrue(result['generation_executed'], result)
        self.assertFalse(result['output_contract_passed'], result)
        self.assertFalse(result['geometry_passed'])


if __name__ == '__main__':
    unittest.main()
