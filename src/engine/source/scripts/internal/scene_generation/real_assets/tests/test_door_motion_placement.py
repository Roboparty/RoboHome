"""Measured continuous door motion must constrain native-size placement."""
import copy
import json
from pathlib import Path
import sys
import unittest

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))
from joint_layout import placement_errors, positions


class DoorMotionPlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = json.loads((Path(__file__).parent / 'fixtures' /
                               'door_motion_saved_poses.json').read_text())['cases']

    def test_three_actual_saved_poses_reject_measured_full_motion(self):
        for case in self.cases:
            with self.subTest(case=case['case']):
                pose, plan = copy.deepcopy(case['pose']), case['plan']
                errors = placement_errors(pose, {}, plan, [])
                motion = [e for e in errors if e['reason'] == 'actual_door_motion_volume']
                self.assertTrue(motion, errors)
                self.assertTrue(all(e['opening_id'].startswith('door__') for e in motion))
                self.assertTrue(all(len(e['opening_range_deg']) == 2 for e in motion))

    def test_actual_native_size_local_search_can_clear_full_motion(self):
        for case in self.cases:
            with self.subTest(case=case['case']):
                pose, plan = copy.deepcopy(case['pose']), case['plan']
                request = {'search': {'grid_step_m': .4, 'critical_boundary_poses': True}}
                candidates = positions(pose, pose, case['room'], plan, {}, request)
                valid = [p for p in candidates if not placement_errors(p, {}, plan, [])]
                self.assertTrue(valid, 'No local native-size pose clears actual door motion')
                self.assertNotEqual(valid[0]['center_xy_m'], pose['center_xy_m'])
                self.assertEqual(valid[0]['dimensions_m'], pose['dimensions_m'])
                self.assertEqual(valid[0]['uniform_scale'], 1.)

    def fixture(self, base=0., height=.4):
        pose = dict(entity_id='body', room_id='room', role='prop', asset_id='native',
                    dimensions_m=[.4, .4, height], canonical_front_axis='+Y',
                    center_xy_m=[1., 1.], yaw_deg=0., base_z_m=base,
                    _inner=[.105, .105, 3.895, 3.895], _access=None)
        zone = dict(door_id='door__test', bounds_xyz_m=[[1.05, .8, 0.], [1.15, 1.2, 2.]],
                    opening_range_deg=[85, 90], contact_margin_m=.003)
        plan = dict(wall_height_m=3., wall_thickness_m=.2, doors=[], windows=[],
                    _door_motion_volumes=[zone])
        return pose, plan, dict(room_id='room', bounds_m=[0., 0., 4., 4.])

    def test_motion_has_no_five_mm_vertical_penetration_waiver(self):
        pose, plan, _ = self.fixture(base=1.9999, height=.2)
        self.assertTrue(any(e['reason'] == 'actual_door_motion_volume'
                            for e in placement_errors(pose, {}, plan, [])))

    def test_xy_sliver_is_not_waived_by_legacy_area_threshold(self):
        pose, plan, _ = self.fixture()
        plan['_door_motion_volumes'][0]['bounds_xyz_m'] = [[1.199999, .8, 0.], [1.3, 1.2, 2.]]
        self.assertTrue(any(e['reason'] == 'actual_door_motion_volume'
                            for e in placement_errors(pose, {}, plan, [])))

    def test_vertical_separation_and_boundary_touch_do_not_block(self):
        for base in (2., 2.001):
            with self.subTest(base=base):
                pose, plan, _ = self.fixture(base=base, height=.2)
                self.assertEqual(placement_errors(pose, {}, plan, []), [])
        pose, plan, _ = self.fixture(base=-.4, height=.4)
        self.assertFalse(any(e['reason'] == 'actual_door_motion_volume'
                             for e in placement_errors(pose, {}, plan, [])))

    def test_generic_candidates_include_measured_motion_edge(self):
        pose, plan, room = self.fixture()
        request = {'search': {'grid_step_m': 2., 'critical_boundary_poses': True}}
        candidates = positions(pose, pose, room, plan, {}, request)
        edge = 1.05 - .2 - .005
        matches = [p for p in candidates if abs(p['center_xy_m'][0] - edge) < 1e-10
                   and p['center_xy_m'][1] == 1. and p['yaw_deg'] == 0.]
        self.assertTrue(matches)
        self.assertEqual(placement_errors(matches[0], {}, plan, []), [])

    def test_rug_specialized_candidates_include_measured_motion_edge(self):
        pose, plan, room = self.fixture(height=.02)
        pose.update(role='rug', _layout_kind='rug', _layout_targets=['table'])
        table = dict(pose, entity_id='table', role='dining_table',
                     dimensions_m=[.1, .1, .7], center_xy_m=[1., 1.])
        assigned = {'table': table}
        request = {'search': {'grid_step_m': 2., 'critical_boundary_poses': True,
                              'rug_center_offsets_m': [0.]}}
        candidates = positions(pose, pose, room, plan, assigned, request)
        edge = 1.05 - .2 - .005
        self.assertTrue(any(abs(p['center_xy_m'][0] - edge) < 1e-10
                            and p['center_xy_m'][1] == 1. for p in candidates))

    def test_suspended_candidates_ignore_motion_below_them(self):
        pose, plan, room = self.fixture(base=2.1, height=.2)
        request = {'search': {'grid_step_m': 2., 'critical_boundary_poses': True}}
        actual = positions(pose, pose, room, plan, {}, request)
        clear = positions(pose, pose, room, dict(plan, _door_motion_volumes=[]), {}, request)
        self.assertEqual([(p['center_xy_m'], p['yaw_deg']) for p in actual],
                         [(p['center_xy_m'], p['yaw_deg']) for p in clear])


class DoorFramePlacementTests(unittest.TestCase):
    def fixture(self, base=0., height=.4):
        pose = dict(entity_id='body', room_id='room', role='prop', asset_id='native',
                    dimensions_m=[.4,.4,height], canonical_front_axis='+Y',
                    center_xy_m=[1.,1.], yaw_deg=0., base_z_m=base,
                    _inner=[.105,.105,3.895,3.895], _access=None)
        frame=dict(object_name='door_frame__test__strike',portal_id='test',
                   frame_role='strike_jamb',bbox_m=[[1.2,.8,0.],[1.3,1.2,2.]])
        plan=dict(wall_height_m=3.,wall_thickness_m=.2,doors=[],windows=[],
                  _door_frame_bounds=[frame])
        return pose,plan,dict(room_id='room',bounds_m=[0.,0.,4.,4.])

    def frame_errors(self, pose, plan):
        return [e for e in placement_errors(pose,{},plan,[]) if e['reason']=='door_frame_clearance']

    def test_touching_and_sub_clearance_separation_rejected(self):
        from joint_layout import structure_pose_blocked
        for gap in (0.,.001,.003):
            pose,plan,_=self.fixture()
            pose['center_xy_m'][0]-=gap
            self.assertTrue(self.frame_errors(pose,plan),gap)
            self.assertTrue(structure_pose_blocked(pose,plan),gap)
        pose,plan,_=self.fixture()
        pose['center_xy_m'][0]-=.00301
        self.assertFalse(self.frame_errors(pose,plan))

    def test_vertical_sliver_and_contact_rejected_but_separation_allowed(self):
        for base in (1.9999,2.):
            pose,plan,_=self.fixture(base=base)
            self.assertTrue(self.frame_errors(pose,plan))
        pose,plan,_=self.fixture(base=2.0001)
        self.assertFalse(self.frame_errors(pose,plan))

    def test_frame_boundary_adds_native_size_safe_pose(self):
        pose,plan,room=self.fixture()
        choices=positions(pose,pose,room,plan,{},dict(search=dict(grid_step_m=2.,critical_boundary_poses=True)))
        edge=1.2-.003-.2-.005
        matches=[p for p in choices if abs(p['center_xy_m'][0]-edge)<1e-9 and p['center_xy_m'][1]==1. and p['yaw_deg']==0.]
        self.assertTrue(matches)
        self.assertFalse(self.frame_errors(matches[0],plan))
        self.assertEqual(matches[0]['dimensions_m'],pose['dimensions_m'])

    def test_missing_frame_field_is_backward_compatible(self):
        pose,plan,room=self.fixture()
        old=dict(plan);old.pop('_door_frame_bounds')
        empty=dict(plan,_door_frame_bounds=[])
        request=dict(search=dict(grid_step_m=2.,critical_boundary_poses=True))
        self.assertEqual(placement_errors(pose,{},old,[]),placement_errors(pose,{},empty,[]))
        self.assertEqual(positions(pose,pose,room,old,{},request),positions(pose,pose,room,empty,{},request))

    def test_frame_identity_is_not_a_furniture_conflict_participant(self):
        from joint_layout import record_conflict_evidence
        pose,plan,_=self.fixture()
        plan['_door_frame_bounds'][0].update(portal_id='other',object_name='other')
        errors=self.frame_errors(pose,plan)
        self.assertTrue(errors)
        stats={}
        record_conflict_evidence(stats,'body',errors,{'body','other'})
        self.assertEqual(stats['conflict_evidence'][0]['entity_ids'],['body'])


if __name__ == '__main__':
    unittest.main()
