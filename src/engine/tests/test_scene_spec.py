import copy
import json
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from scene_spec import (  # noqa: E402
    SceneSpecError,
    compile_native_inputs,
    normalize_scene_spec,
    parse_text_scene,
    write_scene_bundle,
)


class SceneSpecTests(unittest.TestCase):
    def test_text_scene_derives_rooms_entities_and_task_assets(self):
        spec = parse_text_scene(
            "两室一厅，客厅有沙发和电视，厨房有餐桌。把苹果放到餐桌上。",
            seed=17,
        )

        self.assertEqual(spec["schema"], "rhg.scene-spec.v1")
        self.assertEqual(spec["seed"], 17)
        self.assertGreaterEqual(len(spec["rooms"]), 3)
        self.assertTrue(any(row["category"] == "apple" for row in spec["entities"]))
        task = spec["tasks"][0]
        self.assertEqual(task["kind"], "place_on")
        self.assertEqual(task["target_entity_id"], "dining_table")

    def test_normalization_preserves_arbitrary_room_count_and_support_dag(self):
        raw = {
            "schema": "rhg.scene-spec.v1",
            "scene_id": "three_room_demo",
            "seed": 3,
            "rooms": [
                {"room_id": "a", "room_type": "living_room", "dimensions_m": [4, 4, 2.8]},
                {"room_id": "b", "room_type": "kitchen", "dimensions_m": [3, 3, 2.8]},
                {"room_id": "c", "room_type": "study", "dimensions_m": [3, 3, 2.8]},
            ],
            "connections": [{"room_a_id": "a", "room_b_id": "b", "kind": "door"}],
            "entities": [
                {"entity_id": "table", "room_id": "a", "category": "table"},
                {
                    "entity_id": "apple",
                    "room_id": "a",
                    "category": "apple",
                    "support_entity_id": "table",
                },
            ],
            "tasks": [
                {"kind": "place_on", "subject_entity_id": "apple", "target_entity_id": "table"}
            ],
        }
        before = copy.deepcopy(raw)
        spec = normalize_scene_spec(raw)

        self.assertEqual([row["room_id"] for row in spec["rooms"]], ["a", "b", "c"])
        self.assertEqual(spec["entities"][1]["support_entity_id"], "table")
        self.assertEqual(raw, before)
        self.assertEqual(spec["rooms"][0]["bounds_m"], [0.0, 0.0, 4.0, 4.0])

    def test_compile_native_inputs_reports_unresolved_assets_without_faking_ids(self):
        spec = normalize_scene_spec(
            {
                "schema": "rhg.scene-spec.v1",
                "scene_id": "asset_pending",
                "rooms": [{"room_id": "living", "room_type": "living_room", "dimensions_m": [4, 4, 2.8]}],
                "entities": [{"entity_id": "sofa", "room_id": "living", "category": "sofa"}],
            }
        )

        compiled = compile_native_inputs(spec)

        self.assertFalse(compiled["ready_for_native_generation"])
        self.assertEqual(compiled["unresolved_assets"], ["sofa"])
        self.assertNotIn("asset_id", compiled["manifest"]["entities"][0])
        self.assertEqual(compiled["request"]["furniture"][0]["candidate_asset_ids"], [])

    def test_invalid_task_reference_is_rejected(self):
        with self.assertRaisesRegex(SceneSpecError, "unknown task subject"):
            normalize_scene_spec(
                {
                    "schema": "rhg.scene-spec.v1",
                    "rooms": [{"room_id": "living", "dimensions_m": [4, 4, 2.8]}],
                    "entities": [{"entity_id": "table", "room_id": "living", "category": "table"}],
                    "tasks": [{"kind": "place_on", "subject_entity_id": "apple", "target_entity_id": "table"}],
                }
            )

    def test_asset_candidates_are_validated_and_deduplicated(self):
        spec = normalize_scene_spec(
            {
                "schema": "rhg.scene-spec.v1",
                "rooms": [{"room_id": "living", "dimensions_m": [4, 4, 2.8]}],
                "entities": [{
                    "entity_id": "table",
                    "room_id": "living",
                    "category": "table",
                    "candidate_asset_ids": ["table_asset", "table_asset"],
                }],
            }
        )
        self.assertEqual(spec["entities"][0]["candidate_asset_ids"], ["table_asset"])
        with self.assertRaisesRegex(SceneSpecError, "candidate_asset_ids"):
            normalize_scene_spec(
                {
                    "schema": "rhg.scene-spec.v1",
                    "rooms": [{"room_id": "living", "dimensions_m": [4, 4, 2.8]}],
                    "entities": [{
                        "entity_id": "table",
                        "room_id": "living",
                        "category": "table",
                        "candidate_asset_ids": [""],
                    }],
                }
            )

    def test_native_outputs_are_json_serializable(self):
        spec = normalize_scene_spec(
            {
                "schema": "rhg.scene-spec.v1",
                "rooms": [{"room_id": "living", "dimensions_m": [4, 4, 2.8]}],
                "entities": [
                    {
                        "entity_id": "table",
                        "room_id": "living",
                        "category": "table",
                        "candidate_asset_ids": ["table_asset"],
                    }
                ],
            }
        )
        compiled = compile_native_inputs(spec)
        json.dumps(compiled, allow_nan=False)
        self.assertTrue(compiled["ready_for_native_generation"])

    def test_write_scene_bundle_creates_results_contract(self):
        spec = normalize_scene_spec(
            {
                "schema": "rhg.scene-spec.v1",
                "scene_id": "bundle_demo",
                "rooms": [{"room_id": "living", "dimensions_m": [4, 4, 2.8]}],
                "entities": [
                    {
                        "entity_id": "table",
                        "room_id": "living",
                        "category": "table",
                        "asset_id": "table_asset",
                    }
                ],
            }
        )
        root = Path(self.id().replace(".", "_"))
        self.addCleanup(lambda: root.exists() and __import__("shutil").rmtree(root))
        paths = write_scene_bundle(spec, root)

        self.assertTrue((root / "scene_spec.json").is_file())
        self.assertTrue((root / "manifest.json").is_file())
        self.assertTrue((root / "request.json").is_file())
        self.assertTrue((root / "asset_requirements.json").is_file())
        self.assertEqual(paths["manifest"], root / "manifest.json")

