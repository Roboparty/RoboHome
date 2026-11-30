"""Package-completeness regressions; never imports Blender or touches a real case."""
import hashlib
import importlib
import json
from pathlib import Path
import tempfile
import unittest

ROOT = (Path(__file__).resolve().parents[1] / 'src')
RENDERER = 'source/scripts/internal/render/rhg_render_cinematic_v0_2_v10_49_asset_library_hdr_pbr.py'
ASSEMBLER = 'source/scripts/internal/scene_generation/real_assets/blender_replace_render.py'


class GenerationDependenciesTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((ROOT / 'generation_dependencies.py').is_file(),
                        'Early generation-dependency API has not been implemented')
        self.validate = importlib.import_module('generation_dependencies').validate_generation_dependencies
        self.manifest = json.loads((ROOT / 'dependency_restore_manifest.json').read_text())
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.engine = Path(self.temporary.name) / 'engine'
        for relative in self.manifest['required_paths']:
            path = self.engine / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('# complete test package: no imports or executables required\n')

    def test_missing_renderer_and_assembly_reported_together_before_work(self):
        for relative in (RENDERER, ASSEMBLER):
            (self.engine / relative).unlink()
        before = set(self.engine.rglob('*'))
        with self.assertRaises(FileNotFoundError) as caught:
            self.validate(self.engine)
        for relative in (RENDERER, ASSEMBLER):
            self.assertIn(str(self.engine / relative), str(caught.exception))
        self.assertEqual(before, set(self.engine.rglob('*')), 'Preflight must not create runtime state')

    def test_complete_package_passes_without_blender_or_runtime_assets(self):
        report = self.validate(self.engine)
        self.assertTrue(report['passed'])
        self.assertEqual(len(self.manifest['required_paths']), report['checked_count'])
        self.assertEqual(str(self.engine.resolve()), report['engine'])

    def test_directory_cannot_substitute_for_required_renderer(self):
        path = self.engine / RENDERER
        path.unlink()
        path.mkdir()
        with self.assertRaisesRegex(FileNotFoundError, 'rhg_render_cinematic'):
            self.validate(self.engine)

    def test_existing_approved_implementations_are_not_reverted_or_hash_pinned(self):
        path = self.engine / ASSEMBLER
        path.write_text('# approved implementation differs from original release\n')
        before = path.read_bytes()
        self.assertTrue(self.validate(self.engine)['passed'])
        self.assertEqual(before, path.read_bytes())

    def test_missing_engine_has_clear_configuration_error(self):
        missing = self.engine / 'not-an-engine'
        with self.assertRaisesRegex(FileNotFoundError, str(missing)):
            self.validate(missing)

    def test_manifest_includes_dynamic_native_and_package_dependencies(self):
        required = set(self.manifest['required_paths'])
        for relative in (RENDERER, ASSEMBLER, 'source/scripts/run_scene_native_articulations.py',
                         'source/scripts/run_build_scene_package.py',
                         'source/scripts/internal/physics_isaac/rhg_visual_scene_package_v16_60.py',
                         'source/configs/visual_pipeline_v17.json'):
            self.assertIn(relative, required)

    def test_shipped_source_inventory_is_self_contained(self):
        audit = importlib.import_module('generation_dependencies').validate_restoration_provenance
        report = audit(ROOT, self.manifest)
        self.assertTrue(report['passed'])
        self.assertEqual(len(self.manifest['source_sha256']), report['checked_count'])


class RestorationProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.audit = importlib.import_module('generation_dependencies').validate_restoration_provenance
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.baseline = root / 'origin'
        self.tree = root / 'current'
        self.baseline.mkdir()
        self.tree.mkdir()
        self.origin = self.baseline / 'dependency.py'
        self.current = self.tree / 'dependency.py'
        self.patch = root / 'approved.patch'
        self.origin.write_bytes(b'# original dependency\\n')
        self.current.write_bytes(b'# approved changed dependency\\n')
        self.patch.write_bytes(b'-# original dependency\\n+# approved changed dependency\\n')
        self.row = {'path': 'dependency.py', 'origin_path': str(self.origin),
                    'origin_sha256': self.sha(self.origin), 'size_bytes': self.origin.stat().st_size,
                    'current_sha256': self.sha(self.current),
                    'current_size_bytes': self.current.stat().st_size,
                    'superseding_patch': {'path': str(self.patch), 'sha256': self.sha(self.patch),
                                          'size_bytes': self.patch.stat().st_size,
                                          'reason': 'Explicit test update'}}
        self.manifest = {'schema': 'rhg.generation_dependencies.v1',
                         'baseline_root': str(self.baseline), 'restored_files': [self.row]}

    @staticmethod
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_explicit_approved_update_preserves_and_verifies_both_versions(self):
        result = self.audit(self.tree, self.manifest)
        self.assertTrue(result['passed'])
        self.assertTrue(result['files'][0]['approved_update'])
        self.assertNotEqual(result['files'][0]['origin_sha256'],
                            result['files'][0]['current_sha256'])

    def test_unmodified_restored_file_still_uses_original_hash(self):
        for key in ('current_sha256', 'current_size_bytes', 'superseding_patch'):
            self.row.pop(key)
        self.current.write_bytes(self.origin.read_bytes())
        self.assertFalse(self.audit(self.tree, self.manifest)['files'][0]['approved_update'])

    def test_origin_content_tampering_is_rejected(self):
        self.origin.write_bytes(b'# forged original dependency\\n')
        with self.assertRaisesRegex(ValueError, 'origin content mismatch'):
            self.audit(self.tree, self.manifest)

    def test_origin_hash_rewritten_to_current_is_rejected(self):
        self.row['origin_sha256'] = self.row['current_sha256']
        with self.assertRaisesRegex(ValueError, 'origin content mismatch'):
            self.audit(self.tree, self.manifest)

    def test_current_content_tampering_is_rejected(self):
        self.current.write_bytes(b'# unapproved current dependency\\n')
        with self.assertRaisesRegex(ValueError, 'current content mismatch'):
            self.audit(self.tree, self.manifest)

    def test_reverting_current_to_origin_is_rejected(self):
        self.current.write_bytes(self.origin.read_bytes())
        with self.assertRaisesRegex(ValueError, 'current content mismatch'):
            self.audit(self.tree, self.manifest)

    def test_current_size_tampering_is_rejected(self):
        self.row['current_size_bytes'] += 1
        with self.assertRaisesRegex(ValueError, 'current content mismatch'):
            self.audit(self.tree, self.manifest)

    def test_current_hash_without_patch_receipt_is_rejected(self):
        self.row.pop('superseding_patch')
        with self.assertRaisesRegex(ValueError, 'Incomplete approved update receipt'):
            self.audit(self.tree, self.manifest)

    def test_superseding_patch_tampering_is_rejected(self):
        self.patch.write_bytes(b'X' * self.patch.stat().st_size)
        with self.assertRaisesRegex(ValueError, 'superseding patch content mismatch'):
            self.audit(self.tree, self.manifest)

    def test_missing_origin_is_not_silently_accepted(self):
        self.origin.unlink()
        with self.assertRaisesRegex(FileNotFoundError, 'origin file is missing'):
            self.audit(self.tree, self.manifest)

    def test_current_path_escape_is_rejected(self):
        self.row['path'] = '../outside.py'
        with self.assertRaisesRegex(ValueError, 'Invalid or duplicate restoration path'):
            self.audit(self.tree, self.manifest)


if __name__ == '__main__':
    unittest.main()
