import importlib.util
from pathlib import Path
import unittest


class PackedResourceTests(unittest.TestCase):
    def test_packed_bytes_and_active_resource_identity_must_match(self):
        path = Path(__file__).resolve().parents[1] / 'verify_saved_blend.py'
        spec = importlib.util.spec_from_file_location('saved_blend_checker', path)
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        self.assertTrue(hasattr(checker, 'packed_resource_failures'), 'packed content gate is missing')
        expected = [{'image_name': 'source_texture', 'packed_sha256': 'original'}]
        actual = [{'image_name': 'source_texture', 'packed_sha256': 'original'}]
        self.assertEqual(checker.packed_resource_failures(expected, actual), [])
        actual[0]['packed_sha256'] = 'changed'
        self.assertTrue(checker.packed_resource_failures(expected, actual))
        self.assertTrue(checker.packed_resource_failures(expected, []))
        actual[0]['image_name'] = 'unexpected'
        self.assertTrue(checker.packed_resource_failures(expected, actual))
