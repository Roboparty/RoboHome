
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class LibraryPreparationTests(unittest.TestCase):
    def module(self):
        spec = importlib.util.spec_from_file_location('prepare_library_inputs', ROOT / 'prepare_library_inputs.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_registered_archive_alias_and_strict_reuse(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'models/robohousegen/high_quality/GSO-fuel/cup/cup.zip'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'original source archive')
            registered = {'relative_path': _fixture_path('external/assets/high_quality/GSO-fuel/cup/cup.zip'),
                          'size_bytes': source.stat().st_size,
                          'md5': hashlib.md5(source.read_bytes()).hexdigest(),
                          'source_url': 'https://registered.example/cup.zip'}
            archive = root / 'cache/archives/cup.zip'
            receipt = module.ensure_archive(root, registered, archive, timeout_s=1)
            self.assertEqual(archive.read_bytes(), source.read_bytes())
            self.assertEqual(receipt['method'], 'registered_local_copy')
            with patch.object(module.urllib.request, 'urlopen', side_effect=AssertionError('Must not download')):
                reused = module.ensure_archive(root, registered, archive, timeout_s=1)
            self.assertEqual(reused['method'], 'validated_cache')
            archive.write_bytes(b'corrupt')
            with self.assertRaises(ValueError):
                module.ensure_archive(root, registered, archive, timeout_s=1)

    def test_archive_download_uses_registered_url_and_rejects_bad_bytes(self):
        import io
        module = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            registered = {'relative_path': 'missing.zip', 'source_url': 'https://registered.example/source.zip',
                          'size_bytes': 4, 'md5': hashlib.md5(b'good').hexdigest()}
            target = Path(tmp) / 'archives/source.zip'
            with patch.object(module.urllib.request, 'urlopen', return_value=io.BytesIO(b'evil')) as request:
                with self.assertRaises(ValueError):
                    module.ensure_archive(Path(tmp), registered, target, timeout_s=3)
            request.assert_called_once_with(registered['source_url'], timeout=3)
            self.assertFalse(target.exists())

    def test_cache_requires_four_expected_identities_and_dependency_hashes(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            asset = Path(tmp) / 'asset'
            asset.write_bytes(b'source')
            candidates = [{'asset_id': asset_id, 'canonical_path': str(asset), 'runtime_path': str(asset),
                           'asset_sha256': hashlib.sha256(b'source').hexdigest(),
                           'runtime_sha256': hashlib.sha256(b'source').hexdigest(),
                           'source_derivation_provenance': {'source_files_sha256': {str(asset): hashlib.sha256(b'source').hexdigest()},
                                                           'derivative_path': str(asset),
                                                           'derivative_sha256': hashlib.sha256(b'source').hexdigest()}}
                          for asset_id in module.EXPECTED_IDS]
            module.validate_candidates(candidates)
            with self.assertRaises(ValueError):
                module.validate_candidates(candidates[:-1])
            asset.write_bytes(b'changed')
            with self.assertRaises(ValueError):
                module.validate_candidates(candidates)


if __name__ == '__main__':
    unittest.main()
