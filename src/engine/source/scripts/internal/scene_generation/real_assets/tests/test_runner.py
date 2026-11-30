import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / "run_fixed_layout_preview.py"


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(MODULE.exists(), "runner implementation is missing")
        spec = importlib.util.spec_from_file_location("preview_runner", MODULE)
        self.runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.runner)

    def test_process_failure_records_exit_and_log(self):
        with tempfile.TemporaryDirectory() as directory:
            stage = self.runner.run_stage(
                "import", [sys.executable, "-c", "print('bad asset'); raise SystemExit(7)"],
                Path(directory), {},
            )
            self.assertEqual(stage["exit_code"], 7)
            self.assertFalse(stage["passed"])
            self.assertIn("bad asset", Path(stage["log"]).read_text())

    def test_signature_changes_with_asset_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "asset.glb"
            path.write_bytes(b"first")
            before = self.runner.file_signature([path])
            path.write_bytes(b"second")
            self.assertNotEqual(before, self.runner.file_signature([path]))

    def test_acceptance_rejects_missing_room_image(self):
        with tempfile.TemporaryDirectory() as directory:
            scene = Path(directory)
            (scene / "real_asset_import_audit.json").write_text(json.dumps({"passed": True}))
            (scene / "camera_manifest.json").write_text(json.dumps({"views": []}))
            report = self.runner.check_delivery(scene)
            self.assertFalse(report["passed"])
            self.assertTrue(report["failures"])

    def test_binding_requires_successful_matching_source_measurement(self):
        self.assertTrue(hasattr(self.runner, "selected_sources_measured"), "source measurement gate is missing")
        entity = {"source_geometry_probe_key": "key", "canonical_path": "source.usd",
                  "runtime_path": "source.usd", "asset_sha256": "hash", "runtime_sha256": "hash",
                  "source_dimensions_m": [1, 2, 3]}
        probe = {"lookup": {"key": {**entity, "dimensions_m": [1, 2, 3], "passed": True}}}
        probe["lookup"]["key"]["probe_implementation_sha256"] = "current"
        probe["lookup"]["key"]["source_dependency_sha256"] = self.runner.file_signature([MODULE])
        self.assertFalse(self.runner.selected_sources_measured([entity], probe, "changed"))
        self.assertTrue(self.runner.selected_sources_measured([entity], probe, "current"))
        probe["lookup"]["key"]["runtime_sha256"] = "changed"
        self.assertFalse(self.runner.selected_sources_measured([entity], probe, "current"))
        probe["lookup"]["key"]["runtime_sha256"] = "hash"
        probe["lookup"]["key"]["passed"] = False
        self.assertFalse(self.runner.selected_sources_measured([entity], probe, "current"))

    def test_image_gate_rejects_corrupt_and_blank_images(self):
        from PIL import Image
        self.assertTrue(hasattr(self.runner, "verify_render_image"), "image decode gate is missing")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "render.png"
            path.write_bytes(b"not a PNG")
            self.assertFalse(self.runner.verify_render_image(path, (64, 64))["passed"])
            Image.new("RGB", (64, 64), "white").save(path)
            self.assertFalse(self.runner.verify_render_image(path, (64, 64))["passed"])
            image = Image.new("RGB", (64, 64), "white")
            image.paste("black", (0, 0, 32, 64))
            image.save(path)
            self.assertTrue(self.runner.verify_render_image(path, (64, 64))["passed"])
            self.assertFalse(self.runner.verify_render_image(path, (128, 64))["passed"])

    def test_referenced_source_changes_invalidate_measurement_cache(self):
        from source_probe_contract import dependency_hashes_match
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "geometry.usda"
            source.write_text("original referenced geometry")
            record = {"source_dependency_sha256": self.runner.file_signature([source])}
            self.assertTrue(dependency_hashes_match(record))
            source.write_text("changed referenced geometry")
            self.assertFalse(dependency_hashes_match(record))
            source.unlink()
            self.assertFalse(dependency_hashes_match(record))
            self.assertFalse(dependency_hashes_match({}))

    def test_reopen_evidence_must_match_saved_blend_and_audit(self):
        self.assertTrue(hasattr(self.runner, "check_saved_blend_evidence"), "reopen gate is missing")
        with tempfile.TemporaryDirectory() as directory:
            scene = Path(directory)
            blend = scene / (scene.name + ".blend")
            audit = scene / "real_asset_import_audit.json"
            blend.write_bytes(b"saved scene")
            audit.write_text("{}")
            self.assertFalse(self.runner.check_saved_blend_evidence(scene)["passed"])
            evidence = {"passed": True, "blend_sha256": self.runner.file_signature([blend])[str(blend)],
                        "import_audit_sha256": self.runner.file_signature([audit])[str(audit)]}
            (scene / "saved_blend_verification.json").write_text(json.dumps(evidence))
            self.assertTrue(self.runner.check_saved_blend_evidence(scene)["passed"])
            blend.write_bytes(b"changed scene")
            self.assertFalse(self.runner.check_saved_blend_evidence(scene)["passed"])


if __name__ == "__main__":
    unittest.main()
