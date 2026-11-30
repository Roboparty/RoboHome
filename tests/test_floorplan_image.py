import unittest

from floorplan_image import (
    FloorplanImageError,
    FloorplanScaleConfirmationRequired,
    build_floorplan_plan,
    resolve_native_window_candidates,
)


class FloorplanImageTests(unittest.TestCase):
    def observation(self):
        return {
            'rooms': [
                {'label': '卧室', 'room_type': 'bedroom',
                 'bbox_1000': [100, 100, 450, 800], 'confidence': 0.96},
                {'label': '客厅', 'room_type': 'living_room',
                 'bbox_1000': [450, 100, 900, 800], 'confidence': 0.94},
            ],
            'doors': [{'bbox_1000': [440, 400, 460, 470], 'confidence': 0.82}],
            'windows': [{'bbox_1000': [250, 90, 350, 110], 'confidence': 0.87}],
            'dimension_labels': [{
                'text': '7m',
                'line_1000': [[100, 100], [450, 100]],
                'confidence': 0.91,
            }],
            'notes': [],
        }

    def test_builds_metric_rooms_from_confirmed_scale_and_snaps_to_walls(self):
        plan, report = build_floorplan_plan(
            self.observation(),
            image_size=(1000, 1000),
            scale_m_per_pixel=0.02,
            horizontal_lines=[100, 800],
            vertical_lines=[100, 450, 900],
            source_image='test-output/plan.jpg',
            image_sha256='abc',
        )
        self.assertEqual([room['room_id'] for room in plan['rooms']], ['master', 'living'])
        self.assertEqual(plan['rooms'][0]['room_type'], 'master_bedroom')
        self.assertEqual(plan['rooms'][0]['bounds_m'], [0.0, 0.0, 7.0, 14.0])
        self.assertEqual(report['inferred_scale_m_per_pixel'], 0.02)
        self.assertFalse(report['scale_requires_user_confirmation'])
        self.assertEqual(len(plan['image_semantic_candidates']['doors']), 1)
        self.assertEqual(len(plan['window_input_candidates']), 1)
        window = plan['window_input_candidates'][0]
        self.assertEqual(window['room_id'], 'master')
        self.assertEqual(window['side'], 'N')
        self.assertEqual(window['window_interval_m'], [3.0, 5.0])
        self.assertEqual(report['window_candidate_audit'][0]['status'],
                         'accepted_as_native_candidate')
        resolution = resolve_native_window_candidates(
            [window], [{'window_id': 'native_window', 'room_id': 'master'}])
        self.assertEqual(resolution[0]['status'], 'replaced_by_native_window_placement')
        retained = resolve_native_window_candidates(
            [window], [window])
        self.assertEqual(retained[0]['status'], 'retained')

    def test_rejects_overlapping_room_bounds(self):
        observation = self.observation()
        observation['rooms'][1]['bbox_1000'] = [440, 100, 900, 800]
        with self.assertRaisesRegex(FloorplanImageError, 'bounds overlap'):
            build_floorplan_plan(
                observation, image_size=(1000, 1000), scale_m_per_pixel=0.02)

    def test_rejects_low_confidence_room_geometry(self):
        observation = self.observation()
        observation['rooms'][0]['confidence'] = 0.2
        with self.assertRaisesRegex(FloorplanImageError, 'confidence is too low'):
            build_floorplan_plan(
                observation, image_size=(1000, 1000), scale_m_per_pixel=0.02)

    def test_dimension_scale_is_evidence_but_still_requires_confirmation(self):
        with self.assertRaises(FloorplanScaleConfirmationRequired) as raised:
            build_floorplan_plan(
                self.observation(), image_size=(1000, 1000),
                scale_m_per_pixel=None)
        self.assertEqual(raised.exception.draft['room_count'], 2)
        self.assertAlmostEqual(
            raised.exception.draft['inferred_scale_m_per_pixel'], 0.02)
        self.assertTrue(raised.exception.draft['scale_requires_user_confirmation'])


if __name__ == '__main__':
    unittest.main()
