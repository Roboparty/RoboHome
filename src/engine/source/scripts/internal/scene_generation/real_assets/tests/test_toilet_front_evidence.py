from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import bind_fixed_layout as binding


class ToiletFrontEvidenceTests(unittest.TestCase):
    def test_orientation_override_is_a_resolved_external_runtime_input(self):
        from runtime_configuration import DEFAULTS, PATH_KEYS, validate_configuration
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            override_path = root / 'orientation-overrides.json'
            config = validate_configuration(
                {**DEFAULTS, 'source_orientation_overrides': str(override_path)}, root)
            self.assertIn('source_orientation_overrides', PATH_KEYS)
            self.assertEqual(config['source_orientation_overrides'], str(override_path.resolve()))

    def test_source_override_preserves_contract_access_and_is_hash_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'fixture.usda'
            source.write_text('fixture source')
            record = {'canonical_path':str(source), 'asset_sha256':'fixture-hash',
                      'physical_front_axis':'-Y', 'headboard_axis':None,
                      'evidence':{'basis':'verified fixture orientation'}}
            records = {'records':[record]}
            candidate = {'canonical_path':str(source), 'canonical_front_axis':'+Y',
                         'dimensions_m':[.3893299102783203,.68,.7038951516151428]}
            with patch.object(binding,'sha256',return_value=record['asset_sha256']):
                corrected = binding.apply_orientation_overrides([candidate],records)[0]
            self.assertEqual(corrected['canonical_front_axis'],'-Y')
            self.assertEqual(binding.asset_yaw(-90,corrected['canonical_front_axis']),90)
            self.assertEqual(corrected['dimensions_m'],candidate['dimensions_m'])
            self.assertEqual(corrected['source_orientation_evidence'],record['evidence'])
            with patch.object(binding,'sha256',return_value='different_source_revision'):
                unchanged = binding.apply_orientation_overrides([candidate],records)[0]
            self.assertEqual(unchanged['canonical_front_axis'],'+Y')
