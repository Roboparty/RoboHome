
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from types import SimpleNamespace


MODULE = Path(__file__).resolve().parents[1] / 'prepare_gso_source_assets.py'


class GsoSourceTests(unittest.TestCase):
    def module(self):
        self.assertTrue(MODULE.is_file(), 'Source asset preparation module is not implemented')
        spec = importlib.util.spec_from_file_location('gso_source_assets', MODULE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_archive_traversal_rejected_before_any_extraction(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / 'bad.zip'
            with zipfile.ZipFile(archive, 'w') as stream:
                stream.writestr('meshes/model.obj', 'valid')
                stream.writestr('../escaped.obj', 'bad')
            with self.assertRaisesRegex(ValueError, 'Unsafe archive'):
                module.extract_source_archive(archive, root / 'extracted')
            self.assertFalse((root / 'escaped.obj').exists())
            self.assertFalse((root / 'extracted/meshes/model.obj').exists())

    def test_archive_symlink_rejected(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / 'bad.zip'
            with zipfile.ZipFile(archive, 'w') as stream:
                info = zipfile.ZipInfo('meshes/link')
                info.create_system = 3
                info.external_attr = (0o120777 << 16)
                stream.writestr(info, '../../outside')
            with self.assertRaisesRegex(ValueError, 'Unsafe archive'):
                module.extract_source_archive(archive, root / 'extracted')

    def test_valid_nested_sources_extract_and_hash(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / 'source.zip'
            with zipfile.ZipFile(archive, 'w') as stream:
                stream.writestr('meshes/model.obj', 'mtllib model.mtl\n')
                stream.writestr('meshes/model.mtl', 'map_Kd texture.png\n')
                stream.writestr('meshes/texture.png', b'texture')
            files = module.extract_source_archive(archive, root / 'extracted')
            self.assertEqual(len(files), 3)
            self.assertEqual(module.sha256(root / 'extracted/meshes/texture.png'),
                             module.sha256(files[2]))

    def test_changed_source_rejects_cached_derivative(self):
        self.check_changed_cache('source.zip')

    def test_changed_derivative_rejects_cached_derivative(self):
        self.check_changed_cache('source.glb')

    def test_lazy_source_image_is_loaded_before_audit(self):
        module = self.module()
        class Image:
            name = 'texture.png'
            filepath = _fixture_path('source/texture.png')
            size = [2, 2]
            has_data = False
            @property
            def pixels(self):
                self.has_data = True
                return [1.0]
        node = SimpleNamespace(type='TEX_IMAGE', image=Image())
        tree = SimpleNamespace(nodes=[node], links=[SimpleNamespace(from_node=node, to_socket=SimpleNamespace(name='Base Color'))])
        material = SimpleNamespace(name='source', node_tree=tree)
        mesh = SimpleNamespace(data=SimpleNamespace(uv_layers=[1]), material_slots=[SimpleNamespace(material=material)])
        self.assertEqual(len(module.source_material_audit([mesh])['base_color_images']), 1)

    def check_changed_cache(self, changed):
        module = self.module()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, derivative = root / 'source.zip', root / 'source.glb'
            source.write_bytes(b'original source')
            derivative.write_bytes(b'original derivative')
            metadata = {'source_files_sha256': {str(source): module.sha256(source)},
                        'derivative_path': str(derivative), 'derivative_sha256': module.sha256(derivative)}
            module.validate_derivative(metadata)
            (root / changed).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'changed|mismatch'):
                module.validate_derivative(metadata)


if __name__ == '__main__':
    unittest.main()
