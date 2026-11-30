import importlib.util
from pathlib import Path
import tempfile
import unittest


MODULE = Path(__file__).resolve().parents[1] / 'prepare_usd_counter_component.py'


class CounterComponentTests(unittest.TestCase):
    def test_aperture_evidence_requires_exact_wrapper_hash(self):
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            self.module().aperture_metadata({'source_sha256': 'stale'}, 'current')

    def test_aperture_uses_exact_vertices_and_canonical_centering(self):
        loop = {'area_m2': 1, 'vertices_xyz_m': [[1,2,0],[3,2,0],[3,4,0],[1,4,0]]}
        evidence = {'source_sha256':'current', 'loops':[dict(loop, area_m2=10),loop],
                    'boundary_degree_counts':{'2':8}, 'source_hull_centroid_xy_m':[.5,1]}
        result = self.module().aperture_metadata(evidence, 'current')
        self.assertEqual(result['source_aperture_bounds_xy_m'], [[.5,1],[2.5,3]])
        self.assertEqual(result['source_aperture_center_xy_m'], [1.5,2])

    def module(self):
        self.assertTrue(MODULE.is_file(), 'Counter component preparation is not implemented')
        spec = importlib.util.spec_from_file_location('counter_component', MODULE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_only_exact_known_mesh_paths_can_be_excluded(self):
        module = self.module()
        meshes = ['/root/body', '/root/sink']
        self.assertEqual(module.validate_component_selection(meshes, ['/root/sink']), ['/root/body'])
        with self.assertRaisesRegex(ValueError, 'not source mesh'):
            module.validate_component_selection(meshes, ['/root'])

    def test_cannot_remove_all_source_geometry(self):
        module = self.module()
        with self.assertRaisesRegex(ValueError, 'empty'):
            module.validate_component_selection(['/root/body'], ['/root/body'])

    def test_changed_referenced_layer_invalidates_component(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            layer, wrapper = root / 'mesh.usd', root / 'wrapper.usda'
            layer.write_bytes(b'original geometry')
            wrapper.write_bytes(b'reference')
            provenance = {'source_files_sha256': {str(layer): module.sha256(layer)},
                          'wrapper_path': str(wrapper), 'wrapper_sha256': module.sha256(wrapper)}
            module.validate_provenance(provenance)
            layer.write_bytes(b'changed geometry')
            with self.assertRaisesRegex(ValueError, 'source dependency'):
                module.validate_provenance(provenance)

    def test_changed_wrapper_invalidates_component(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            layer, wrapper = root / 'mesh.usd', root / 'wrapper.usda'
            layer.write_bytes(b'original geometry')
            wrapper.write_bytes(b'reference')
            provenance = {'source_files_sha256': {str(layer): module.sha256(layer)},
                          'wrapper_path': str(wrapper), 'wrapper_sha256': module.sha256(wrapper)}
            wrapper.write_bytes(b'changed reference')
            with self.assertRaisesRegex(ValueError, 'wrapper'):
                module.validate_provenance(provenance)


if __name__ == '__main__':
    unittest.main()
