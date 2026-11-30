"""Contract tests for additive, evidence-limited spatial prior evaluation."""

import copy
import importlib
import json
import unittest


try:
    evaluate_priors = importlib.import_module(
        "engine.spatial_priors"
    ).evaluate_priors
except ModuleNotFoundError as error:
    if error.name != "engine.spatial_priors":
        raise
    evaluate_priors = None


SOURCE = "a" * 64
OTHER = "b" * 64


def scene():
    return {"entities": [
        {"entity_id": "desk", "asset_sha256": SOURCE,
         "center_xy_m": [7, 9], "yaw_deg": 37, "frozen": True},
        {"entity_id": "shelf", "asset_sha256": SOURCE},
    ], "required_entity_ids": ["desk", "shelf"]}


def reservation(support="desk", bounds=None):
    return {"support_entity_id": support,
            "bounds_xy_m": [0, 0, 1, 1] if bounds is None else bounds,
            "purpose": "task clearance"}


def evidence():
    return {"surfaces": [
        {"entity_id": "desk", "bounds_xy_m": [0, 0, 2, 2],
         "source_sha256": SOURCE},
        {"entity_id": "shelf", "bounds_xy_m": [0, 0, 2, 2],
         "source_sha256": SOURCE},
    ], "reservations": [reservation()]}


def motif(**changes):
    result = {"motif_id": "paired", "entity_ids": ["desk", "shelf"],
              "source_sha256": SOURCE,
              "relative_preferences": {"relation": "near", "weight": 0.5}}
    result.update(changes)
    return result


class SpatialPriorsTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(evaluate_priors, "evaluate_priors is not implemented")

    def evaluate(self, manifest, priors, status):
        before = copy.deepcopy((manifest, priors))
        result = evaluate_priors(manifest, priors)
        self.assertEqual((manifest, priors), before)
        self.assertEqual(result["status"], status, result)
        self.assertEqual(result["schema"], "frontier.spatial-priors.v1")
        self.assertEqual(result["scope"], "rectangular-measured-surface")
        self.assertIs(result["physical_qualified"], False)
        self.assertIs(result["whole_task_acceptance"], False)
        self.assertIs(result["global_validation_required"], True)
        self.assertIsInstance(result["reservations"], list)
        self.assertIsInstance(result["accepted_motif_ids"], list)
        for diagnostic in result["diagnostics"]:
            self.assertEqual(set(diagnostic), {"code", "entity_ids", "message"})
            self.assertIsInstance(diagnostic["entity_ids"], list)
            self.assertTrue(diagnostic["code"])
            self.assertTrue(diagnostic["message"])
        json.dumps(result, allow_nan=False)
        return result

    def assert_code(self, result, code):
        self.assertIn(code, [item["code"] for item in result["diagnostics"]])

    def test_absent_and_empty_requests(self):
        for priors in (None, {}, {"reservations": [], "motifs": []}):
            with self.subTest(priors=priors):
                result = self.evaluate({}, priors, "not_requested")
                self.assertEqual(result["reservations"], [])

    def test_measured_rectangle_is_feasible_in_local_coordinates(self):
        priors = evidence()
        result = self.evaluate(scene(), priors, "geometry_feasible")
        self.assertEqual(result["reservations"], priors["reservations"])
        self.assertEqual(result["diagnostics"], [])

    def test_reservation_may_equal_surface_boundary(self):
        priors = evidence()
        priors["reservations"][0]["bounds_xy_m"] = [0, 0, 2, 2]
        self.evaluate(scene(), priors, "geometry_feasible")

    def test_positive_area_overlap_rejected_but_edge_contact_allowed(self):
        for bounds, status in (([0.5, 0.5, 1.5, 1.5], "geometry_rejected"),
                               ([1, 0, 2, 1], "geometry_feasible"),
                               ([1, 1, 2, 2], "geometry_feasible")):
            with self.subTest(bounds=bounds):
                priors = evidence()
                priors["reservations"].append(reservation(bounds=bounds))
                result = self.evaluate(scene(), priors, status)
                if status == "geometry_rejected":
                    self.assert_code(result, "reservation_overlap")

    def test_different_surfaces_do_not_conflict(self):
        priors = evidence()
        priors["reservations"].append(reservation("shelf"))
        self.evaluate(scene(), priors, "geometry_feasible")

    def test_out_of_bounds_rejected(self):
        priors = evidence()
        priors["reservations"][0]["bounds_xy_m"] = [-0.1, 0, 1, 1]
        result = self.evaluate(scene(), priors, "geometry_rejected")
        self.assert_code(result, "reservation_out_of_bounds")

    def test_invalid_bounds_rejected(self):
        for bounds in ([0, 0, 0, 1], [1, 0, 0, 1], [0, 0, 1],
                       [0, 0, "1", 1], [False, 0, 1, 1],
                       [0, 0, float("nan"), 1], [0, 0, float("inf"), 1],
                       [0, 0, 10 ** 1000, 1], None):
            with self.subTest(bounds=repr(bounds)):
                priors = evidence()
                priors["reservations"][0]["bounds_xy_m"] = bounds
                result = self.evaluate(scene(), priors, "geometry_rejected")
                self.assert_code(result, "invalid_reservation")
                self.assertEqual(result["reservations"], [])

    def test_missing_reservation_fields_rejected(self):
        for key in ("support_entity_id", "bounds_xy_m", "purpose"):
            priors = evidence()
            del priors["reservations"][0][key]
            result = self.evaluate(scene(), priors, "geometry_rejected")
            self.assert_code(result, "invalid_reservation")

    def test_no_implicit_surface_from_manifest_aabb_or_polygon(self):
        manifest = scene()
        manifest["entities"][0].update(
            bounds_xy_m=[0, 0, 2, 2], support_polygon_xy_m=[[0, 0], [2, 0], [0, 2]])
        result = self.evaluate(manifest, {"reservations": [reservation()]},
                               "insufficient_evidence")
        self.assert_code(result, "missing_surface")

    def test_incomplete_or_stale_surface_evidence(self):
        for change, code in (({"source_sha256": OTHER}, "stale_surface"),
                             ({"source_sha256": None}, "invalid_surface"),
                             ({"source_sha256": "aabb"}, "invalid_surface"),
                             ({"bounds_xy_m": [0, 0, 0, 1]}, "invalid_surface")):
            with self.subTest(change=change):
                priors = evidence()
                priors["surfaces"][0].update(change)
                result = self.evaluate(scene(), priors, "insufficient_evidence")
                self.assert_code(result, code)

    def test_duplicate_surfaces_are_ambiguous_even_when_identical(self):
        priors = evidence()
        priors["surfaces"].append(copy.deepcopy(priors["surfaces"][0]))
        result = self.evaluate(scene(), priors, "insufficient_evidence")
        self.assert_code(result, "duplicate_surface")

    def test_unknown_support_or_entity_inventory_is_insufficient(self):
        for manifest in ({}, {"entities": None}, {"entities": [None]},
                         {"entities": []}, {"entities": [{"entity_id": []}]},
                         {"entities": scene()["entities"] * 2}):
            with self.subTest(manifest=manifest):
                self.evaluate(manifest, evidence(), "insufficient_evidence")

    def with_child(self):
        manifest = scene()
        manifest["entities"].append({
            "entity_id": "cup", "supported_by_entity_id": "desk",
            "asset_sha256": OTHER, "yaw_deg": 45, "size_xy_m": [0.1, 0.1],
            "center_xy_m": [20, 20], "frozen": True, "required": True})
        priors = evidence()
        priors["footprints"] = [{
            "entity_id": "cup", "support_entity_id": "desk",
            "bounds_xy_m": [0.2, 0.2, 0.4, 0.4], "source_sha256": OTHER}]
        return manifest, priors

    def test_explicit_existing_child_footprint_conflict(self):
        manifest, priors = self.with_child()
        result = self.evaluate(manifest, priors, "geometry_rejected")
        self.assert_code(result, "reservation_footprint_overlap")
        conflict = next(d for d in result["diagnostics"]
                        if d["code"] == "reservation_footprint_overlap")
        self.assertEqual(conflict["entity_ids"], ["desk", "cup"])

    def test_explicit_child_footprint_clearance_and_edge_contact(self):
        for bounds in ([1, 0, 1.5, 0.5], [1.1, 1.1, 1.5, 1.5]):
            manifest, priors = self.with_child()
            priors["footprints"][0]["bounds_xy_m"] = bounds
            self.evaluate(manifest, priors, "geometry_feasible")

    def test_missing_child_footprint_never_inferred_from_size_or_yaw(self):
        manifest, priors = self.with_child()
        del priors["footprints"]
        result = self.evaluate(manifest, priors, "insufficient_evidence")
        self.assert_code(result, "missing_child_footprint")
        self.assertNotIn("reservation_footprint_overlap",
                         [d["code"] for d in result["diagnostics"]])

    def test_bad_footprint_evidence_cannot_establish_clearance(self):
        for change, code in (({"source_sha256": SOURCE}, "stale_footprint"),
                             ({"support_entity_id": "shelf"}, "footprint_support_mismatch"),
                             ({"bounds_xy_m": None}, "invalid_footprint"),
                             ({"entity_id": "missing"}, "unknown_footprint_entity")):
            manifest, priors = self.with_child()
            priors["footprints"][0].update(change)
            result = self.evaluate(manifest, priors, "insufficient_evidence")
            self.assert_code(result, code)

    def test_unhashed_explicit_footprint_is_usable_when_hash_not_supplied(self):
        manifest, priors = self.with_child()
        del priors["footprints"][0]["source_sha256"]
        result = self.evaluate(manifest, priors, "geometry_rejected")
        self.assert_code(result, "reservation_footprint_overlap")

    def test_valid_motif_remains_soft_metadata(self):
        priors = {"motifs": [motif()]}
        result = self.evaluate(scene(), priors, "geometry_feasible")
        self.assertEqual(result["accepted_motif_ids"], ["paired"])
        self.assertNotIn("entities", result)
        self.assertNotIn("coordinates", result)
        self.assert_code(result, "motif_soft_preference")

    def test_stale_motif_is_not_retrieved(self):
        result = self.evaluate(scene(), {"motifs": [motif(source_sha256=OTHER)]},
                               "insufficient_evidence")
        self.assertEqual(result["accepted_motif_ids"], [])
        self.assert_code(result, "stale_motif")

    def test_every_referenced_asset_hash_is_checked(self):
        manifest = scene()
        manifest["entities"][1]["asset_sha256"] = OTHER
        result = self.evaluate(manifest, {"motifs": [motif()]}, "insufficient_evidence")
        self.assertEqual(result["accepted_motif_ids"], [])
        self.assert_code(result, "stale_motif")

    def test_missing_manifest_asset_hash_allows_only_soft_retrieval(self):
        manifest = scene()
        for entity in manifest["entities"]:
            del entity["asset_sha256"]
        result = self.evaluate(manifest, {"motifs": [motif()]}, "geometry_feasible")
        self.assertEqual(result["accepted_motif_ids"], ["paired"])

    def test_latest_metric_layout_null_hash_is_unavailable_not_stale(self):
        manifest = scene()
        manifest["entities"][0]["asset_sha256"] = None
        self.evaluate(manifest, evidence(), "geometry_feasible")
        result = self.evaluate(manifest, {"motifs": [motif()]}, "geometry_feasible")
        self.assertEqual(result["accepted_motif_ids"], ["paired"])

    def test_latest_metric_layout_parent_relation_requires_explicit_footprint(self):
        manifest, priors = self.with_child()
        child = manifest["entities"][-1]
        child["parent_entity_id"] = child.pop("supported_by_entity_id")
        self.evaluate(manifest, priors, "geometry_rejected")
        del priors["footprints"]
        result = self.evaluate(manifest, priors, "insufficient_evidence")
        self.assert_code(result, "missing_child_footprint")

    def test_conflicting_support_aliases_are_insufficient(self):
        manifest, priors = self.with_child()
        manifest["entities"][-1]["support_entity_id"] = "shelf"
        result = self.evaluate(manifest, priors, "insufficient_evidence")
        self.assert_code(result, "invalid_support_relation")

    def test_invalid_motif_metadata_is_not_retrieved(self):
        for changes in ({"source_sha256": None}, {"source_sha256": "old"},
                        {"motif_id": ""}, {"entity_ids": ["missing"]},
                        {"entity_ids": ["desk", "desk"]}, {"entity_ids": []},
                        {"entity_ids": [["desk"]]}, {"relative_preferences": None},
                        {"relative_preferences": {}},
                        {"relative_preferences": {"weight": float("nan")}},
                        {"relative_preferences": {"pose": object()}}):
            with self.subTest(changes=changes):
                # object() does not compare equal after deepcopy; use the API directly.
                result = evaluate_priors(scene(), {"motifs": [motif(**changes)]})
                self.assertEqual(result["status"], "insufficient_evidence", result)
                self.assertEqual(result["accepted_motif_ids"], [])

    def test_duplicate_motif_id_accepts_neither_variant(self):
        priors = {"motifs": [motif(), motif(source_sha256=OTHER)]}
        result = self.evaluate(scene(), priors, "insufficient_evidence")
        self.assertEqual(result["accepted_motif_ids"], [])
        self.assert_code(result, "duplicate_motif")

    def test_coordinates_in_preferences_cannot_move_or_delete_entities(self):
        priors = evidence()
        priors["motifs"] = [motif(relative_preferences={
            "center_xy_m": [900, 900], "yaw_deg": 0, "delete_entity_ids": ["desk"]})]
        manifest = scene()
        result = self.evaluate(manifest, priors, "geometry_feasible")
        self.assertEqual(manifest["entities"][0]["center_xy_m"], [7, 9])
        self.assertNotIn("relative_preferences", result)

    def test_rejected_geometry_takes_precedence_over_missing_evidence(self):
        priors = evidence()
        priors["reservations"] += [reservation(bounds=[0.2, 0.2, 0.5, 0.5]),
                                   reservation("absent")]
        result = self.evaluate(scene(), priors, "geometry_rejected")
        self.assert_code(result, "reservation_overlap")

    def test_output_is_detached_from_input(self):
        priors = evidence()
        before = copy.deepcopy(priors)
        result = self.evaluate(scene(), priors, "geometry_feasible")
        result["reservations"][0]["bounds_xy_m"][0] = -999
        self.assertEqual(priors, before)

    def test_invalid_top_level_inputs_do_not_raise(self):
        for priors in ([], "bad", 5, {"reservations": None}, {"surfaces": {}},
                       {"motifs": "bad"}, {"footprints": None},
                       {"reservations": [None]}, {"motifs": [None]},
                       {"surfaces": [None]}, {"footprints": [None]},
                       {"reseravtions": [reservation()]}):
            with self.subTest(priors=priors):
                result = evaluate_priors(scene(), priors)
                self.assertIn(result["status"], {"geometry_rejected", "insufficient_evidence"})
        self.evaluate(None, evidence(), "insufficient_evidence")

    def test_invalid_available_asset_hash_cannot_be_ignored(self):
        for value in ("bad", [], 1):
            manifest = scene()
            manifest["entities"][0]["asset_sha256"] = value
            self.evaluate(manifest, evidence(), "insufficient_evidence")


if __name__ == "__main__":
    unittest.main()
