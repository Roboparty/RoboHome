import json
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE))

from generate_scene import build_input_spec, main  # noqa: E402
from scene_spec import SceneSpecError  # noqa: E402


class GenerateSceneEntryTests(unittest.TestCase):
    def test_build_input_spec_combines_description_and_task(self):
        spec = build_input_spec(
            description="客厅有沙发和电视，厨房有餐桌。",
            task="把苹果放到餐桌上。",
            seed=9,
        )
        self.assertEqual(spec["seed"], 9)
        self.assertEqual(spec["tasks"][0]["kind"], "place_on")
        self.assertIn("apple", {row["entity_id"] for row in spec["entities"]})

    def test_main_writes_results_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "results"
            code = main([
                "--description", "客厅有沙发。",
                "--output", str(output),
                "--seed", "4",
            ])
            self.assertEqual(code, 0)
            self.assertTrue((output / "scene_spec.json").is_file())
            self.assertTrue((output / "manifest.json").is_file())
            self.assertTrue((output / "request.json").is_file())
            result = json.loads((output / "compile_result.json").read_text())
            self.assertEqual(result["scene_spec"]["seed"], 4)

    def test_floorplan_image_uses_explicit_geometry_sidecar(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "layout.png"
            sidecar = root / "layout.scene.json"
            image.write_bytes(b"synthetic-png")
            sidecar.write_text(json.dumps({
                "schema": "rhg.scene-spec.v1",
                "scene_id": "image_scene",
                "rooms": [{"room_id": "living", "dimensions_m": [4, 4, 2.8]}],
                "entities": [],
            }))
            spec = build_input_spec(floorplan=image, seed=6)
            self.assertEqual(spec["source"]["kind"], "floorplan_image")
            self.assertEqual(spec["source"]["path"], str(image.resolve()))
            with self.assertRaises(SceneSpecError):
                build_input_spec(floorplan=root / "missing.png")

    def test_floorplan_task_is_carried_into_native_request(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / "layout.png"
            sidecar = root / "layout.scene.json"
            image.write_bytes(b"synthetic-png")
            sidecar.write_text(json.dumps({
                "schema": "rhg.scene-spec.v1",
                "scene_id": "image_scene",
                "rooms": [{"room_id": "dining", "room_type": "dining_room", "dimensions_m": [4, 4, 2.8]}],
                "entities": [{"entity_id": "dining_table", "room_id": "dining", "category": "dining_table"}],
            }))
            spec = build_input_spec(floorplan=image, task="把苹果放到餐桌上。")
            self.assertEqual(spec["task_text"], "把苹果放到餐桌上。")
            self.assertEqual(spec["tasks"][0]["subject_entity_id"], "apple")
            self.assertIn("apple", {row["entity_id"] for row in spec["entities"]})

