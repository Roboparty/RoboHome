"""Synthetic image replay, OpenCV evidence, metric precision and scale policy."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import floorplan_image as floorplan


ROOT = (Path(__file__).resolve().parents[1] / 'src')
FIXTURES = ROOT.parent / 'tests/fixtures/floorplan'
SLAB_PATH = ROOT / 'engine/source/scripts/internal/scene_generation/floor_slab.py'
spec = importlib.util.spec_from_file_location('floor_slab_026', SLAB_PATH)
slab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(slab)


def load_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


class SyntheticFloorplanTests(unittest.TestCase):
    def setUp(self):
        self.observation = load_json(FIXTURES / 'synthetic_apartment_observation.json')
        self.geometry = load_json(FIXTURES / 'synthetic_apartment_geometry.json')
        self.truth = load_json(ROOT.parent / 'examples/floorplan/synthetic_apartment.truth.json')
        snaps = [row['opencv_wall_snaps_px'] for row in self.geometry['room_evidence']]
        self.horizontal = self.geometry['wall_lines_px']['horizontal']
        self.vertical = self.geometry['wall_lines_px']['vertical']
        self.extent_x = max(row['right'] for row in snaps) - min(row['left'] for row in snaps)
        self.extent_y = max(row['bottom'] for row in snaps) - min(row['top'] for row in snaps)

    def build(self, scale=None, observation=None, **kwargs):
        return floorplan.build_floorplan_plan(
            observation if observation is not None else self.observation,
            image_size=tuple(self.geometry['image_size_px']), scale_m_per_pixel=scale,
            horizontal_lines=self.horizontal, vertical_lines=self.vertical, **kwargs)

    def assert_millimeters(self, rooms):
        for room in rooms:
            for value in room['bounds_m']:
                self.assertEqual(value, round(value, 3), (room['room_id'], value))

    def with_minimal_topology(self, rooms):
        # Preserve the synthetic adjacency graph. Rebuild only floor_slab's three
        # geometric fields, using the native generator's millimeter rounding.
        by_id = {room['room_id']: room['bounds_m'] for room in rooms}
        adjacencies = []
        for original in self.geometry['floor_plan']['topology_adjacencies']:
            owners = original['room_ids']
            axis = 1 if original['wall_orientation'] == 'H' else 0
            tangent = 1 - axis
            first, second = sorted((by_id[owner] for owner in owners),
                                   key=lambda bounds: bounds[axis] + bounds[axis + 2])
            adjacencies.append({
                'room_ids': owners, 'wall_orientation': original['wall_orientation'],
                'wall_line_m': round((first[axis + 2] + second[axis]) / 2, 3),
                'overlap_interval_m': [round(max(first[tangent], second[tangent]), 3),
                                       round(min(first[tangent + 2], second[tangent + 2]), 3)],
            })
        return {'rooms': rooms, 'topology_adjacencies': adjacencies}

    def test_synthetic_image_entry_replay_scale_precision_and_floor_slab(self):
        width, height = self.geometry['image_size_px']
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / 'model'
            model.mkdir()
            (model / 'config.json').write_text('{}')
            with patch.dict(os.environ, {'RHG_FLOORPLAN_OBSERVATION_CACHE': ''}), \
                    patch.object(floorplan, '_observe_floorplan',
                                 return_value=self.observation) as observe, \
                    patch.object(floorplan, '_wall_lines', return_value=(
                        width, height, self.horizontal, self.vertical,
                        self.geometry['opencv_wall_evidence'])):
                plan, report = floorplan.extract_floorplan_from_jpg(
                    ROOT.parent / 'examples/floorplan/synthetic_apartment.jpg', model_path=model,
                    scale_m_per_pixel=None, artifact_dir=Path(directory) / 'artifacts')
            observe.assert_called_once()
        estimate = report['scale_m_per_pixel']
        self.assertLessEqual(abs(estimate / self.truth['scale_m_per_pixel'] - 1), .015)
        self.assertEqual(report['scale_source'], 'auto_dimension_and_area_text')
        self.assertEqual(report['scale_estimation']['dimension_candidate_count'], 4)
        extent_x, extent_y = self.extent_x, self.extent_y
        self.assertAlmostEqual(estimate, (9.4 / extent_x + 6.7 / extent_y) / 2)
        self.assertEqual(report['rejected_evidence'], [])
        self.assertEqual(report['warnings'], [])
        self.assertEqual([r['opencv_wall_snaps_px'] for r in report['room_evidence']],
                         [r['opencv_wall_snaps_px'] for r in self.geometry['room_evidence']])
        for evidence, extent, orientation in zip(report['dimension_evidence'],
                                                 (extent_x, extent_y, extent_y, extent_x),
                                                 ('H', 'V', 'V', 'H')):
            self.assertEqual(evidence['source'], 'total_dimension_extent')
            self.assertEqual(evidence['extent_px'], extent)
            self.assertEqual(evidence['orientation'], orientation)
        self.assertTrue(all(r['source'] == 'room_area_text' for r in report['area_evidence']))
        self.assertEqual(report['opencv_wall_evidence'], self.geometry['opencv_wall_evidence'])
        self.assert_millimeters(plan['rooms'])
        compiled = slab.compile_floor_cells(self.with_minimal_topology(plan['rooms']))
        self.assertEqual(len(compiled['room_ids']), 5)
        self.assertTrue(compiled['cells'])

    def test_unrounded_synthetic_manifest_reproduces_interval_failure(self):
        with self.assertRaisesRegex(ValueError, 'adjacency interval exceeds its room overlap'):
            slab.compile_floor_cells(self.geometry['floor_plan'])

    def test_generated_millimeter_rooms_work_with_synthetic_topology(self):
        original = self.geometry['floor_plan']
        plan, _ = self.build(original['image_input']['scale_m_per_pixel'])
        expected = copy.deepcopy(original['rooms'])
        for room in expected:
            room['bounds_m'] = [round(value, 3) for value in room['bounds_m']]
        self.assertEqual(plan['rooms'], expected)
        self.assert_millimeters(plan['rooms'])
        compiled = slab.compile_floor_cells({
            'rooms': plan['rooms'], 'topology_adjacencies': original['topology_adjacencies']})
        self.assertEqual(len(compiled['room_ids']), 5)
        self.assertTrue(compiled['cells'])

    def test_singleton_text_boxes_normalize_without_trusting_model_flags(self):
        for row in self.observation['dimension_labels']:
            row['geometry_kind'] = 'line_endpoints'
        _, report = self.build()
        self.assertEqual(report['scale_estimation']['dimension_candidate_count'], 4)
        self.assertEqual(report['dimension_evidence'][0]['line_1000'],
                         [[330, 70], [660, 90]])
        self.assertTrue(all(row['geometry_kind'] == 'text_box'
                            for row in report['dimension_evidence']))

    def test_segment_text_box_is_unused_but_real_line_endpoints_are_usable(self):
        value = copy.deepcopy(self.observation)
        value['dimension_labels'].extend([
            {'text': '3500 mm', 'line_1000': [[200, 70, 260, 90]], 'confidence': 1},
            {'text': '3500 mm', 'line_1000': [[200, 60], [488, 60]], 'confidence': 1},
        ])
        _, report = self.build(observation=value)
        box, line = report['dimension_evidence'][-2:]
        self.assertIsNone(box['inferred_scale_m_per_pixel'])
        self.assertEqual(box['rejection_reason'], 'segment_text_box_has_no_line_endpoints')
        self.assertEqual(line['source'], 'dimension_line')
        self.assertAlmostEqual(line['inferred_scale_m_per_pixel'],
                               3.5 / (288 * self.geometry['image_size_px'][0] / 1000))

    def test_side_text_box_overrides_horizontal_text_shape(self):
        value = copy.deepcopy(self.observation)
        # Horizontally written text at the left of the envelope still measures Y.
        value['dimension_labels'][1]['line_1000'] = [[10, 450, 80, 470]]
        _, report = self.build(observation=value)
        evidence = report['dimension_evidence'][1]
        self.assertEqual(evidence['orientation'], 'V')
        self.assertAlmostEqual(evidence['inferred_scale_m_per_pixel'], 6.7 / self.extent_y)

    def test_text_box_needs_opencv_extent_not_a_vlm_room_extent(self):
        _, report = floorplan.build_floorplan_plan(
            self.observation, image_size=tuple(self.geometry['image_size_px']),
            scale_m_per_pixel=self.truth['scale_m_per_pixel'])
        self.assertTrue(all(row['inferred_scale_m_per_pixel'] is None
                            for row in report['dimension_evidence']))

    def test_low_confidence_total_text_box_does_not_supply_scale(self):
        for row in self.observation['dimension_labels']:
            row['confidence'] = .79
        _, report = self.build()
        self.assertEqual(report['scale_source'], 'auto_area_text')
        self.assertEqual(report['scale_estimation']['dimension_candidate_count'], 0)


class ScaleSourcePolicyTests(unittest.TestCase):
    def test_legacy_forms_preserve_genuine_skewed_line_endpoints(self):
        value = {
            'rooms': [{'label': '客厅', 'room_type': 'living_room',
                       'bbox_1000': [100, 100, 900, 900], 'confidence': 1}],
            'dimension_labels': [
                {'text': '4 m', 'line_1000': [[100, 50], [500, 51]], 'confidence': 1,
                 'geometry_kind': 'text_box'},  # Model flags cannot override local provenance.
                {'text': '8 m', 'line_1000': [[100, 950], [900, 950]], 'confidence': 1}],
        }
        for form in ('points', 'flat'):
            with self.subTest(form=form):
                if form == 'flat':
                    for row in value['dimension_labels']:
                        row['line_1000'] = row['line_1000'][0] + row['line_1000'][1]
                _, report = floorplan.build_floorplan_plan(
                    value, image_size=(1000, 1000), scale_m_per_pixel=None,
                    horizontal_lines=[100, 900], vertical_lines=[100, 900])
                self.assertEqual(report['scale_estimation']['dimension_candidate_count'], 2)
                self.assertTrue(all(row['source'] == 'dimension_line'
                                    for row in report['dimension_evidence']))
                self.assertAlmostEqual(report['dimension_evidence'][0]['inferred_scale_m_per_pixel'],
                                       4 / (400 ** 2 + 1) ** .5)

    def test_partial_internal_snaps_cannot_stand_in_for_outer_extent(self):
        value = {
            'rooms': [{'label': '客厅', 'room_type': 'living_room',
                       'bbox_1000': bounds, 'confidence': 1}
                      for bounds in ([100, 100, 300, 900], [300, 100, 600, 900],
                                     [600, 100, 900, 900])],
            'dimension_labels': [
                {'text': '8 m', 'line_1000': [[200, 50, 400, 60]], 'confidence': 1},
                {'text': '8 m', 'line_1000': [[500, 950, 700, 960]], 'confidence': 1}],
        }
        with self.assertRaises(floorplan.FloorplanScaleConfirmationRequired) as raised:
            floorplan.build_floorplan_plan(
                value, image_size=(1000, 1000), scale_m_per_pixel=None,
                horizontal_lines=[100, 900], vertical_lines=[300, 600])
        self.assertEqual(raised.exception.draft['scale_estimation']['candidate_count'], 0)

    def test_dimension_median_wins_and_warning_threshold_is_three_percent(self):
        for difference in (0, .02, .03, .03001, .07, .10):
            with self.subTest(difference=difference):
                result = floorplan._scale_estimation([.01, .01], [.01 * (1 + difference)] * 5)
                self.assertTrue(result['accepted'])
                self.assertAlmostEqual(result['inferred_scale_m_per_pixel'], .01)
                self.assertEqual(bool(result['warnings']), difference > .03)

    def test_source_difference_above_ten_percent_requires_confirmation(self):
        value = {
            'rooms': [{'label': '客厅', 'room_type': 'living_room',
                       'bbox_1000': [100, 100, 900, 900], 'confidence': 1,
                       'area_text': f'{640000 * .011001 ** 2} m²'}],
            'dimension_labels': [
                {'text': '8 m', 'line_1000': [[100, 50], [900, 50]], 'confidence': 1},
                {'text': '8 m', 'line_1000': [[100, 950], [900, 950]], 'confidence': 1}],
        }
        with self.assertRaises(floorplan.FloorplanScaleConfirmationRequired) as raised:
            floorplan.build_floorplan_plan(value, image_size=(1000, 1000), scale_m_per_pixel=None)
        self.assertGreater(raised.exception.draft['scale_estimation'][
            'source_median_difference_fraction'], .10)

    def test_source_policy_uses_within_source_spread(self):
        result = floorplan._scale_estimation([.0095, .0105], [.0100, .0108])
        self.assertGreater(result['spread_fraction'], .10)
        self.assertTrue(result['accepted'])
        self.assertAlmostEqual(result['inferred_scale_m_per_pixel'], .01)
        self.assertTrue(result['warnings'])

    def test_warning_is_in_report_and_explicit_user_scale_still_wins(self):
        value = {
            'rooms': [{'label': '客厅', 'room_type': 'living_room',
                       'bbox_1000': [100, 100, 900, 900], 'confidence': 1,
                       'area_text': f'{640000 * .0107 ** 2} m²'}],
            'dimension_labels': [
                {'text': '8 m', 'line_1000': [[100, 50], [900, 50]], 'confidence': 1},
                {'text': '8 m', 'line_1000': [[100, 950], [900, 950]], 'confidence': 1}],
        }
        for confirmed in (None, .012):
            with self.subTest(confirmed=confirmed):
                _, report = floorplan.build_floorplan_plan(
                    value, image_size=(1000, 1000), scale_m_per_pixel=confirmed)
                self.assertTrue(report['warnings'])
                self.assertEqual(report['scale_m_per_pixel'], confirmed or .01)


if __name__ == '__main__':
    unittest.main()
