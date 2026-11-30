"""Unittest contract suite; active geometry tests require Shapely >= 2."""
import builtins
import copy
import importlib
import importlib.util
import json
from pathlib import Path
import unittest
from unittest import mock


def rectangle(x0=-0.5, y0=-0.4, x1=0.5, y1=0.4):
    return {"type": "Polygon", "coordinates": [
        [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]
    ]}


def support(identifier="table", height=0.75):
    return {"entity_id": identifier, "source_asset_id": "source:table",
            "surface": {"xy_m": [0.0, 0.0], "height_m": height,
                        "region": rectangle(), "planning_only": True},
            "approach_clearance_width_m": 0.9}


class TaskPrecheckTests(unittest.TestCase):
    def setUp(self):
        self.manifest = {"entities": [
            {"entity_id": "table", "dimensions_m": [100, 100, 100]},
            {"entity_id": "shelf", "role": "dresser"}]}
        self.task = {"support_entity_ids": ["table"],
                     "target_dimensions_m": [0.4, 0.3, 0.2],
                     "support_height_range_m": [0.5, 0.95],
                     "minimum_approach_width_m": 0.8,
                     "measured_supports": [support()]}

    def evaluate(self, task=None, manifest=None):
        try:
            module = importlib.import_module("engine.task_precheck")
        except ModuleNotFoundError:
            self.fail("The additive task_precheck module has not been implemented")
        return module.evaluate_task(self.manifest if manifest is None else manifest,
                                    self.task if task is None else task)

    def assert_status(self, result, status):
        self.assertEqual(result["schema"], "frontier.task-geometry-precheck.v1")
        self.assertEqual(result["status"], status)
        self.assertIs(result["passed"], status == "geometry_feasible")
        for flag in ("physical_qualified", "native_preflight_queried", "whole_task_acceptance"):
            self.assertIs(result[flag], False)
        self.assertIsInstance(result["diagnostics"], list)
        for row in result["diagnostics"]:
            self.assertIsInstance(row["code"], str)
            self.assertIsInstance(row["entity_ids"], list)
            self.assertIsInstance(row["message"], str)
        json.dumps(result, allow_nan=False)

    def codes(self, result):
        return {row["code"] for row in result["diagnostics"]}

    def test_complete_evidence_is_cheap_geometry_only(self):
        result = self.evaluate()
        self.assert_status(result, "geometry_feasible")
        self.assertEqual(result["eligible_support_entity_ids"], ["table"])

    def test_none_and_empty_task_are_not_requested(self):
        module = None
        for task in ({}, None):
            if task is None:
                module = importlib.import_module("engine.task_precheck")
                result = module.evaluate_task(self.manifest, None)
            else:
                result = self.evaluate(task=task)
            self.assert_status(result, "not_requested")
            self.assertEqual(result["eligible_support_entity_ids"], [])
            self.assertEqual(result["diagnostics"], [])

    def test_import_and_tasks_without_regions_do_not_load_shapely(self):
        original_import = builtins.__import__

        def without_shapely(name, *args, **kwargs):
            if name == "shapely" or name.startswith("shapely."):
                self.fail("Shapely must stay lazy until region geometry is supplied")
            return original_import(name, *args, **kwargs)

        path = Path(__file__).resolve().parents[1] / "task_precheck.py"
        spec = importlib.util.spec_from_file_location("precheck_dependency_audit", path)
        module = importlib.util.module_from_spec(spec)
        task = copy.deepcopy(self.task)
        task["measured_supports"][0]["surface"].pop("region")
        with mock.patch("builtins.__import__", side_effect=without_shapely):
            spec.loader.exec_module(module)
            for absent in (None, {}):
                self.assert_status(module.evaluate_task(self.manifest, absent), "not_requested")
            self.assert_status(module.evaluate_task(self.manifest, task), "insufficient_evidence")

    def test_missing_or_incompatible_shapely_raises_explicit_dependency_error(self):
        original_import = builtins.__import__
        for error in (ImportError("missing Shapely"), OSError("incompatible binary")):
            def without_shapely(name, *args, **kwargs):
                if name == "shapely" or name.startswith("shapely."):
                    raise error
                return original_import(name, *args, **kwargs)

            with self.subTest(error=error), mock.patch("builtins.__import__", side_effect=without_shapely):
                with self.assertRaisesRegex(RuntimeError, "Shapely >= 2"):
                    self.evaluate()

    def test_no_measured_surface_does_not_use_entity_bounds(self):
        self.task.pop("measured_supports")
        result = self.evaluate()
        self.assert_status(result, "insufficient_evidence")
        self.assertIn("missing_measured_support", self.codes(result))

    def test_anchor_and_height_are_not_surface_extents(self):
        row = self.task["measured_supports"][0]
        row["surface"].pop("region")
        row["bounds_world_m"] = [[-100, -100, 0], [100, 100, 100]]
        row["surface"]["area_m2"] = 10000
        result = self.evaluate()
        self.assert_status(result, "insufficient_evidence")
        self.assertIn("missing_surface_region", self.codes(result))

    def test_missing_request_fields_are_insufficient_evidence(self):
        for field in ("support_entity_ids", "target_dimensions_m"):
            with self.subTest(field=field):
                task = copy.deepcopy(self.task)
                task.pop(field)
                self.assert_status(self.evaluate(task), "insufficient_evidence")
        self.task["support_entity_ids"] = []
        self.assert_status(self.evaluate(), "insufficient_evidence")

    def test_each_missing_surface_field_is_insufficient(self):
        for field in ("surface", "xy_m", "height_m"):
            with self.subTest(field=field):
                task = copy.deepcopy(self.task)
                row = task["measured_supports"][0]
                (row if field == "surface" else row["surface"]).pop(field)
                self.assert_status(self.evaluate(task), "insufficient_evidence")

    def test_native_footprint_too_large_is_rejected_without_scaling(self):
        self.task["target_dimensions_m"] = [1.1, 0.3, 0.2]
        result = self.evaluate()
        self.assert_status(result, "geometry_rejected")
        self.assertIn("support_footprint_outside_region", self.codes(result))
        self.assertEqual(result["eligible_support_entity_ids"], [])

    def test_fixed_anchor_and_orientation_do_not_search_for_other_poses(self):
        self.task["measured_supports"][0]["surface"]["xy_m"] = [0.4, 0]
        self.assert_status(self.evaluate(), "geometry_rejected")
        self.task["measured_supports"][0]["surface"]["xy_m"] = [0, 0]
        self.task["target_dimensions_m"] = [0.3, 0.9, 0.2]
        self.assert_status(self.evaluate(), "geometry_rejected")

    def test_measured_height_outside_range_is_rejected(self):
        self.task["measured_supports"][0]["surface"]["height_m"] = 0.4
        result = self.evaluate()
        self.assert_status(result, "geometry_rejected")
        self.assertIn("support_height_out_of_range", self.codes(result))

    def test_explicit_approach_width_is_checked(self):
        self.task["measured_supports"][0]["approach_clearance_width_m"] = 0.6
        result = self.evaluate()
        self.assert_status(result, "geometry_rejected")
        self.assertIn("approach_width_below_minimum", self.codes(result))

    def test_missing_required_approach_does_not_infer_room_clearance(self):
        self.task["measured_supports"][0].pop("approach_clearance_width_m")
        self.manifest["floor_plan"] = {"rooms": [{"bounds_m": [-100, -100, 100, 100]}]}
        result = self.evaluate()
        self.assert_status(result, "insufficient_evidence")
        self.assertIn("missing_approach_clearance", self.codes(result))

    def test_unrequested_approach_and_height_limits_are_not_invented(self):
        self.task.pop("minimum_approach_width_m")
        self.task.pop("support_height_range_m")
        self.task["measured_supports"][0].pop("approach_clearance_width_m")
        self.task["measured_supports"][0]["surface"]["height_m"] = 2.0
        self.assert_status(self.evaluate(), "geometry_feasible")

    def test_boundaries_are_inclusive(self):
        self.task["target_dimensions_m"] = [1.0, 0.8, 0.2]
        self.task["support_height_range_m"] = [0.75, 0.75]
        self.task["minimum_approach_width_m"] = 0.9
        self.assert_status(self.evaluate(), "geometry_feasible")

    def test_hole_under_footprint_is_rejected(self):
        self.task["measured_supports"][0]["surface"]["region"]["coordinates"].append(
            [[-0.05, -0.05], [0.05, -0.05], [0.05, 0.05], [-0.05, 0.05], [-0.05, -0.05]])
        self.assert_status(self.evaluate(), "geometry_rejected")

    def test_hole_away_from_footprint_is_allowed(self):
        self.task["measured_supports"][0]["surface"]["region"]["coordinates"].append(
            [[0.3, 0.2], [0.4, 0.2], [0.4, 0.3], [0.3, 0.3], [0.3, 0.2]])
        self.assert_status(self.evaluate(), "geometry_feasible")

    def test_hole_matching_footprint_boundary_is_rejected(self):
        self.task["measured_supports"][0]["surface"]["region"]["coordinates"].append(
            rectangle(-0.2, -0.15, 0.2, 0.15)["coordinates"][0])
        self.assert_status(self.evaluate(), "geometry_rejected")

    def test_small_holes_are_not_forgiven_by_area_tolerance(self):
        self.task["measured_supports"][0]["surface"]["region"]["coordinates"].append(
            rectangle(-1e-12, -1e-12, 1e-12, 1e-12)["coordinates"][0])
        self.assert_status(self.evaluate(), "geometry_rejected")

    def test_ring_winding_and_tuple_coordinates_from_existing_mapping_are_allowed(self):
        region = self.task["measured_supports"][0]["surface"]["region"]
        region["coordinates"] = (tuple(tuple(point) for point in reversed(region["coordinates"][0])),)
        self.assert_status(self.evaluate(), "geometry_feasible")

    def test_concavity_between_corners_cannot_pass(self):
        self.task["measured_supports"][0]["surface"]["region"]["coordinates"] = [[
            [-0.5, -0.4], [0.5, -0.4], [0.5, 0.4], [0.05, 0.4],
            [0.05, 0.0], [-0.05, 0.0], [-0.05, 0.4], [-0.5, 0.4], [-0.5, -0.4]]]
        self.assert_status(self.evaluate(), "geometry_rejected")

    def test_multipolygon_cannot_bridge_disconnected_supports(self):
        region = {"type": "MultiPolygon", "coordinates": [
            rectangle(-0.5, -0.4, -0.05, 0.4)["coordinates"],
            rectangle(0.05, -0.4, 0.5, 0.4)["coordinates"]]}
        self.task["measured_supports"][0]["surface"]["region"] = region
        self.assert_status(self.evaluate(), "geometry_rejected")
        self.task["measured_supports"][0]["surface"]["xy_m"] = [0.275, 0]
        self.assert_status(self.evaluate(), "geometry_feasible")

    def test_missing_evidence_takes_precedence_when_no_candidate_passes(self):
        self.task["target_dimensions_m"] = [10, 10, 1]
        self.task["measured_supports"][0].pop("approach_clearance_width_m")
        result = self.evaluate()
        self.assert_status(result, "insufficient_evidence")
        self.assertIn("support_footprint_outside_region", self.codes(result))

    def test_candidates_are_alternatives_and_output_order_is_request_order(self):
        self.task["support_entity_ids"] = ["shelf", "table"]
        self.task["measured_supports"].append(support("shelf"))
        self.assertEqual(self.evaluate()["eligible_support_entity_ids"], ["shelf", "table"])
        self.task["measured_supports"].pop(0)
        result = self.evaluate()
        self.assert_status(result, "geometry_feasible")
        self.assertEqual(result["eligible_support_entity_ids"], ["shelf"])

    def test_all_candidates_with_complete_failing_evidence_are_rejected(self):
        self.task["support_entity_ids"] = ["shelf", "table"]
        self.task["measured_supports"].append(support("shelf", height=2.0))
        self.task["measured_supports"][0]["approach_clearance_width_m"] = 0.1
        self.assert_status(self.evaluate(), "geometry_rejected")

    def test_inputs_and_returned_entity_id_lists_are_independent(self):
        original = copy.deepcopy((self.manifest, self.task))
        result = self.evaluate()
        self.assertEqual((self.manifest, self.task), original)
        result["eligible_support_entity_ids"].append("other")
        self.assertEqual((self.manifest, self.task), original)

    def test_duplicate_and_unknown_ids_raise_value_error(self):
        cases = []
        task = copy.deepcopy(self.task)
        task["support_entity_ids"] *= 2
        cases.append((self.manifest, task))
        task = copy.deepcopy(self.task)
        task["support_entity_ids"] = ["unknown"]
        cases.append((self.manifest, task))
        for identifier in ("table", "unknown"):
            task = copy.deepcopy(self.task)
            task["measured_supports"].append(support(identifier))
            cases.append((self.manifest, task))
        manifest = copy.deepcopy(self.manifest)
        manifest["entities"].append({"entity_id": "table"})
        cases.append((manifest, self.task))
        for manifest, task in cases:
            with self.subTest(manifest=manifest, task=task), self.assertRaises(ValueError):
                self.evaluate(task, manifest)

    def test_nonfinite_boolean_and_nonpositive_dimensions_raise_value_error(self):
        for value in (float("nan"), float("inf"), -float("inf"), True, 0, -1, "0.4"):
            for index in range(3):
                with self.subTest(value=value, index=index):
                    task = copy.deepcopy(self.task)
                    task["target_dimensions_m"][index] = value
                    with self.assertRaises(ValueError):
                        self.evaluate(task)

    def test_invalid_numeric_evidence_and_ranges_raise_value_error(self):
        for field in ("height_m", "xy_m", "region", "approach_clearance_width_m"):
            with self.subTest(field=field):
                task = copy.deepcopy(self.task)
                row = task["measured_supports"][0]
                if field == "approach_clearance_width_m":
                    row[field] = float("nan")
                elif field == "height_m":
                    row["surface"][field] = True
                elif field == "xy_m":
                    row["surface"][field][0] = float("inf")
                else:
                    row["surface"][field]["coordinates"][0][0][0] = float("nan")
                with self.assertRaises(ValueError):
                    self.evaluate(task)
        for field, value in (("support_height_range_m", [1, 0]),
                             ("support_height_range_m", [0, float("inf")]),
                             ("minimum_approach_width_m", -1),
                             ("minimum_approach_width_m", True)):
            task = copy.deepcopy(self.task)
            task[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.evaluate(task)

    def test_malformed_records_and_unsupported_constraints_raise_value_error(self):
        cases = [("target_dimensions_m", [1, 2]), ("support_entity_ids", "table"),
                 ("support_entity_ids", [True]), ("measured_supports", {}),
                 ("measured_supports", [None]), ("robot_reach_m", 1.5)]
        for field, value in cases:
            task = copy.deepcopy(self.task)
            task[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.evaluate(task)
        for task in ([], False, "task"):
            with self.subTest(task=task), self.assertRaises(ValueError):
                self.evaluate(task)

    def test_invalid_region_is_not_used_as_measured_area(self):
        for region in ({"type": "Point", "coordinates": [0, 0]},
                       {"type": "Polygon", "coordinates": []},
                       {"type": "Polygon", "coordinates": [
                           [[0, 0], [1, 1], [0, 1], [1, 0], [0, 0]]]}):
            task = copy.deepcopy(self.task)
            task["measured_supports"][0]["surface"]["region"] = region
            with self.subTest(region=region), self.assertRaises(ValueError):
                self.evaluate(task)

    def test_invalid_ring_and_hole_topology_raise_value_error(self):
        outer = rectangle()["coordinates"][0]
        bad_rings = [outer[:-1],
                     [[0, 0], [1, 0], [0.5, 0], [0.5, 1], [0, 0]],
                     [[0, 0], [1, 0], [1, 1], [0, 0], [0, 0]]]
        bad_polygons = [[ring] for ring in bad_rings]
        outside_hole = rectangle(2, 2, 3, 3)["coordinates"][0]
        big_hole = rectangle(-0.3, -0.3, 0.3, 0.3)["coordinates"][0]
        nested_hole = rectangle(-0.1, -0.1, 0.1, 0.1)["coordinates"][0]
        crossing_hole = rectangle(0.2, 0.2, 0.4, 0.35)["coordinates"][0]
        bad_polygons.extend([[outer, outside_hole], [outer, big_hole, nested_hole],
                             [outer, big_hole, crossing_hole]])
        for coordinates in bad_polygons:
            task = copy.deepcopy(self.task)
            task["measured_supports"][0]["surface"]["region"]["coordinates"] = coordinates
            with self.subTest(coordinates=coordinates), self.assertRaises(ValueError):
                self.evaluate(task)

    def test_overlapping_multipolygon_components_are_invalid(self):
        self.task["measured_supports"][0]["surface"]["region"] = {
            "type": "MultiPolygon", "coordinates": [rectangle()["coordinates"],
                                                     rectangle()["coordinates"]]}
        with self.assertRaises(ValueError):
            self.evaluate()

    def test_footprint_collapsed_by_float64_coordinate_resolution_is_rejected(self):
        surface = self.task["measured_supports"][0]["surface"]
        surface["xy_m"] = [1e20, 0]
        surface["region"] = rectangle(1e20 - 1e6, -1, 1e20 + 1e6, 1)
        with self.assertRaisesRegex(ValueError, "float64"):
            self.evaluate()

    def test_translated_decimal_footprints_allow_representational_roundoff(self):
        for x, y in ((2.0, 2.0), (-2.0, -2.0), (0.7, 1.3), (12.34, -5.67)):
            task = copy.deepcopy(self.task)
            task["target_dimensions_m"] = [0.1, 0.1, 0.2]
            surface = task["measured_supports"][0]["surface"]
            surface["xy_m"] = [x, y]
            surface["region"] = rectangle(x - 0.5, y - 0.5, x + 0.5, y + 0.5)
            with self.subTest(anchor=[x, y]):
                self.assert_status(self.evaluate(task), "geometry_feasible")

    def test_noncollapsed_but_severely_distorted_float64_spans_are_rejected(self):
        for width in (0.2, 0.3):
            task = copy.deepcopy(self.task)
            task["target_dimensions_m"] = [width, 0.1, 0.2]
            surface = task["measured_supports"][0]["surface"]
            surface["xy_m"] = [1e15, 0]
            surface["region"] = rectangle(1e15 - 100, -1, 1e15 + 100, 1)
            with self.subTest(width=width), self.assertRaisesRegex(ValueError, "float64"):
                self.evaluate(task)

    def test_roundoff_tolerance_does_not_enlarge_measured_support(self):
        self.task["target_dimensions_m"] = [0.1, 0.1, 0.2]
        surface = self.task["measured_supports"][0]["surface"]
        surface["xy_m"] = [2.0, 2.0]
        surface["region"] = rectangle(1.95001, 1.95001, 2.04999, 2.04999)
        result = self.evaluate()
        self.assert_status(result, "geometry_rejected")
        self.assertIn("support_footprint_outside_region", self.codes(result))

    def test_unrepresentable_float64_geometry_areas_are_rejected(self):
        for size in (1e-200, 1e200):
            task = copy.deepcopy(self.task)
            task["measured_supports"][0]["surface"]["region"] = rectangle(-size, -size, size, size)
            task["target_dimensions_m"] = [size, size, 0.2]
            with self.subTest(size=size), self.assertRaisesRegex(ValueError, "float64"):
                self.evaluate(task)


if __name__ == "__main__":
    unittest.main()
