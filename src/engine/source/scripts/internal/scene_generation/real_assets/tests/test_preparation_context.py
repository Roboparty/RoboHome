import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import source_probe_contract as contract


class PreparationContextTests(unittest.TestCase):
    def setUp(self):
        self.previous_context=(contract._PREPARATION_CONTEXT_CONFIGURED,contract._BLENDER_VERSION_CONTEXT,contract._MDL_SEARCH_PATH_CONTEXT)

    def tearDown(self):
        contract._PREPARATION_CONTEXT_CONFIGURED,contract._BLENDER_VERSION_CONTEXT,contract._MDL_SEARCH_PATH_CONTEXT=self.previous_context
        contract.current_preparation_signatures.cache_clear()

    def test_current_version_preserves_existing_scope_identity(self):
        signatures={'native_importer_graph':'unchanged'}
        record={'blender_version':'5.2.1','probe_implementation_scope':{'mode':'native_importer_graph','sha256':'unchanged'}}
        contract.configure_preparation_context([],blender_version='5.2.1')
        self.assertTrue(contract.record_implementation_matches(record,'new-full',signatures))
        contract.configure_preparation_context([],blender_version='5.3.0')
        self.assertFalse(contract.record_implementation_matches(record,'new-full',signatures))

    def test_missing_version_fails_closed(self):
        contract.configure_preparation_context([],blender_version='5.2.1')
        self.assertFalse(contract.record_implementation_matches({'probe_implementation_sha256':'same'},'same',{}))
        contract.configure_preparation_context([],blender_version=None)
        self.assertFalse(contract.record_implementation_matches({'blender_version':'5.2.1','probe_implementation_sha256':'same'},'same',{}))

    def test_binary_output_parser(self):
        self.assertEqual(contract.parse_blender_version('Blender 5.2.1\n build date: yesterday'),'5.2.1')
        self.assertEqual(contract.parse_blender_version('Blender 5.2.1 LTS\n build date: yesterday'),'5.2.1 LTS')
        with self.assertRaises(ValueError):
            contract.parse_blender_version('not a Blender binary')
