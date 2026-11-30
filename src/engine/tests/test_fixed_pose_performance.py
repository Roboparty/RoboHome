"""Fixed native poses bypass search grids, retaining ordinary validation metadata."""
import copy
import hashlib
import importlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import engine as opt3


NATIVE = Path(next(iter(opt3.__path__))) / 'source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(NATIVE))
joint = importlib.import_module(
    'engine.source.scripts.internal.scene_generation.real_assets.joint_layout')
repair = importlib.import_module('repair_constraints')


class FixedPosePerformanceTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(Path(joint.__file__).resolve(), NATIVE / 'joint_layout.py')
        self.entity = dict(entity_id='fixed', asset_id='native', role='lamp', room_id='room',
                           center_xy_m=[500., 500.], yaw_deg=0., base_z_m=0.,
                           dimensions_m=[.4, .4, .7])
        self.candidate = dict(asset_id='native', canonical_front_axis='+Y',
                              dimensions_m=[.4, .4, .7], asset_sha256='a' * 64)
        self.room = dict(room_id='room', bounds_m=[0., 0., 1000., 1000.])
        self.plan = dict(rooms=[self.room], wall_thickness_m=.2, wall_height_m=3.)
        self.request = dict(furniture=[dict(entity_id='fixed')],
                            search=dict(grid_step_m=.05), support_region_policy='mesh_union',
                            functional_layout_policy='legacy')

    def poses(self, assigned=None):
        self.request['search_constraints'] = dict(schema=repair.SCHEMA, fixed_entities=[self.entity])
        helper = repair.RepairConstraints(self.request)
        return joint.positions(self.entity, self.candidate, self.room, self.plan,
                               assigned or {}, self.request, constraints=helper)

    def bounded_range(self, *args):
        result = range(*args)
        self.assertLess(len(result), 256, 'Fixed pose attempted a native search grid')
        return result

    def measured_support(self, parent):
        x, y = [v / 2 for v in parent['dimensions_m'][:2]]
        z = parent['source_support_plane_offset_m']
        row = dict(identity=dict(asset_id='fixture-parent'),
            triangles_xyz_m=[[[-x, -y, z], [x, -y, z], [x, y, z]],
                             [[-x, -y, z], [x, y, z], [-x, y, z]]],
            upward_planes=[dict(height_m=z, area_m2=4*x*y)])
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / 'surface.json'
        path.write_text(json.dumps(row))
        parent['_surface_feedback'] = dict(row, evidence_path=str(path),
            evidence_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        parent.setdefault('yaw_deg', 0.)
        x, y = [v / 2 for v in self.candidate['dimensions_m'][:2]]
        self.candidate['_layout_contact_hull'] = [[-x, -y], [x, -y], [x, y], [-x, y]]

    def test_fixed_floor_pose_never_enumerates_large_fine_grid(self):
        with patch.object(joint, 'range', side_effect=self.bounded_range, create=True):
            poses = self.poses()
        self.assertEqual(len(poses), 1)
        self.assertEqual(poses[0]['center_xy_m'], self.entity['center_xy_m'])

    def test_fixed_surface_pose_skips_dense_grid_and_feasible_center_search(self):
        parent = dict(entity_id='parent', room_id='room', center_xy_m=[500., 500.],
                      dimensions_m=[900., 900., .7], source_support_plane_offset_m=.7,
                      _original_center=[500., 500.], contract_yaw_deg=0., _original_contract_yaw=0.,
                      yaw_deg=0., base_z_m=0.)
        self.entity.update(support_entity_id='parent', base_z_m=.7)
        self.measured_support(parent)
        with patch.object(joint, 'range', side_effect=self.bounded_range, create=True), patch(
                'support_regions.feasible_centers', side_effect=AssertionError('Fixed pose reduced a search grid')):
            poses = self.poses({'parent': parent})
        self.assertEqual(len(poses), 1)
        self.assertEqual(poses[0]['base_z_m'], .7)
        self.entity['base_z_m'] = 1.2
        self.assertEqual(self.poses({'parent': parent}), [])

    def test_fixed_wall_pose_skips_offsets_but_uses_actual_wall_alignment(self):
        parent = dict(entity_id='parent', room_id='room', center_xy_m=[500., .5],
                      dimensions_m=[900., .4, .7], wall_anchor='S',
                      _original_center=[500., .5], contract_yaw_deg=0., _original_contract_yaw=0.,
                      yaw_deg=0., base_z_m=0.)
        self.entity.update(support_entity_id='parent', center_xy_m=[500., .305],
                           wall_anchor='S', layout_relation='wall_mounted', base_z_m=1.4)
        self.plan['_wall_mesh_bounds'] = {'south': [[0., -.1, 0.], [1000., .1, 3.]]}
        with patch.object(joint, 'range', side_effect=self.bounded_range, create=True):
            poses = self.poses({'parent': parent})
        self.assertEqual(len(poses), 1)
        self.assertEqual(poses[0]['measured_wall_mount']['object_name'], 'south')
        self.assertAlmostEqual(poses[0]['center_xy_m'][1], .305)
        self.assertEqual(poses[0]['base_z_m'], 1.4)

    def test_fixed_pose_skips_specialized_and_tv_point_generators(self):
        self.room['bounds_m'] = [0., 0., 6., 6.]
        self.entity['center_xy_m'] = [2., 2.]
        self.request['functional_layout_policy'] = 'source_attributes_v1'
        parent = dict(entity_id='parent', center_xy_m=[2., 2.], dimensions_m=[1., 1., .7],
                      source_support_plane_offset_m=.7, base_z_m=0.,
                      _original_center=[2., 2.], contract_yaw_deg=0., _original_contract_yaw=0.)
        self.entity.update(support_entity_id='parent', base_z_m=.7)
        self.measured_support(parent)
        with patch('functional_layout.specialized_points', side_effect=AssertionError('Specialized grid')), patch(
                'functional_asset_policy.constrain_tv_points', side_effect=AssertionError('TV point generator')), patch(
                'support_regions.feasible_centers', side_effect=AssertionError('Support center generator')):
            self.assertEqual(len(self.poses({'parent': parent})), 1)

    def test_fixed_pose_rebuilds_access_and_retains_native_source_metadata(self):
        self.room['bounds_m'] = [0., 0., 6., 6.]
        self.entity.update(center_xy_m=[2., 2.], role='desk', dimensions_m=[1., .5, .7],
                           operation_space_xy_m=[0., 0., .1, .1])
        self.candidate['dimensions_m'] = [1., .5, .7]
        snapshot = copy.deepcopy((self.entity, self.candidate))
        pose, = self.poses()
        self.assertEqual(pose['_access'], [1.5, 2.25, 2.5, 2.9699999999999998])
        self.assertEqual(pose['asset_sha256'], self.candidate['asset_sha256'])
        self.assertEqual(pose['_inner'], [.10500000000000001, .10500000000000001, 5.895, 5.895])
        self.assertEqual((self.entity, self.candidate), snapshot)
        obstacle = dict(self.entity, entity_id='obstacle', role='lamp', center_xy_m=[2., 2.6],
                        dimensions_m=[.2, .2, .7])
        self.assertIn('functional_access', [e['reason'] for e in joint.placement_errors(
            pose, {'obstacle': obstacle}, self.plan, [])])


if __name__ == '__main__':
    unittest.main()
