"""curation_paths: locations come from the environment, nothing is guessed, a missing one names its variable."""
import importlib
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / 'tools' / 'asset_curation'
sys.path.insert(0, str(TOOLS))
import curation_paths as paths   # noqa: E402

ALL = {meta[0]: '/x/' + name for name, meta in paths.VARIABLES.items()}


class Locations(unittest.TestCase):
    def test_values_come_from_the_environment(self):
        with mock.patch.dict(os.environ, ALL):
            for name, (variable, _) in paths.VARIABLES.items():
                self.assertEqual(getattr(paths, name), '/x/' + name)

    def test_an_unset_variable_stops_the_script_and_names_itself(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit) as caught:
                paths.W
        self.assertIn('RHG_CURATION_WORK', str(caught.exception))

    def test_only_the_variables_a_script_reads_are_needed(self):
        with mock.patch.dict(os.environ, {'RHG_RETRIEVAL_DIR': '/r'}, clear=True):
            self.assertEqual(paths.L, '/r')

    def test_the_source_root_needs_no_setting(self):
        self.assertTrue((Path(paths.S) / 'engine').is_dir())

    def test_unknown_names_are_an_attribute_error(self):
        with self.assertRaises(AttributeError):
            paths.NOPE

    def test_usd_site_is_added_only_when_requested(self):
        before = list(sys.path)
        with mock.patch.dict(os.environ, {}, clear=True):
            paths.add_usd_site()
        self.assertEqual(sys.path, before)
        with mock.patch.dict(os.environ, {'RHG_USD_SITE': '/usd-site'}):
            paths.add_usd_site()
        self.assertEqual(sys.path[0], '/usd-site')
        sys.path.remove('/usd-site')


if __name__ == '__main__':
    unittest.main()
