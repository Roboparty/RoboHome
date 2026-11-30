"""Auto-generated bedside side preference cannot certify a one-sided domain."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import functional_layout as functional
import joint_layout as joint
from repair_constraints import RepairConstraints


class AutomaticBedsideTests(unittest.TestCase):
    def fixture(self,side='N',automatic=True,inferred_sign=-1):
        bed=dict(entity_id='bed',asset_id='bed-source',role='bed',room_id='guest',
            center_xy_m=[2.5,2.5],dimensions_m=[2.,2.,1.],yaw_deg=0.,base_z_m=0.,wall_anchor='N')
        table=dict(entity_id='table',asset_id='table-source',role='side_table',room_id='guest',
            center_xy_m=([1.,2.5] if inferred_sign<0 else [4.,2.5]),dimensions_m=[.4,.5,.5],yaw_deg=180.,base_z_m=0.,
            front_target_entity_id='bed',layout_relation='nightstand_back_flush_with_bed_head_wall')
        if automatic:
            table['requirements']=dict(automatic_front_target_entity_id='bed',best_effort_furnishing=True)
        relations=[]
        functional.augment([bed,table],relations)
        parent=dict(bed,wall_anchor=side,center_xy_m={'N':[2.5,3.895],'S':[2.5,1.105],
            'E':[3.895,2.5],'W':[1.105,2.5]}[side])
        plan=dict(rooms=[dict(room_id='guest',bounds_m=[0.,0.,5.,5.])],wall_height_m=3.,wall_thickness_m=.2,
                  doors=[],windows=[])
        request=dict(search=dict(grid_step_m=.4),support_region_policy='legacy_vertex',floor_cover_policy='legacy',
            furniture=[dict(entity_id='bed'),dict(entity_id='table')])
        candidate=dict(asset_id='table-source',dimensions_m=[.4,.5,.5],canonical_front_axis='+Y')
        return table,parent,plan,request,candidate,relations

    def poses(self,fixture,constraints=None):
        table,parent,plan,request,candidate,_=fixture
        return joint.positions(table,candidate,plan['rooms'][0],plan,{'bed':parent},request,constraints)

    def side_rank(self,table,parent,pose):
        head={'N':(0,1),'S':(0,-1),'E':(1,0),'W':(-1,0)}[parent['wall_anchor']]
        right=(head[1],-head[0])
        value=sum((pose['center_xy_m'][i]-parent['center_xy_m'][i])*right[i] for i in (0,1))
        return 0 if value*table['_bedside_sign']>0 else 1

    def test_automatic_both_sides_are_available_and_inferred_side_remains_first_for_every_wall(self):
        for inferred_sign in (-1,1):
            for wall in ('N','S','E','W'):
                with self.subTest(wall=wall,inferred_sign=inferred_sign):
                    f=self.fixture(wall,inferred_sign=inferred_sign)
                    before=copy.deepcopy(f)
                    poses=self.poses(f)
                    self.assertGreater(len(poses),2)
                    ranks=[self.side_rank(f[0],f[1],p) for p in poses]
                    self.assertEqual(ranks,sorted(ranks))
                    for rank in (0,1):
                        first=next(p for p in poses if self.side_rank(f[0],f[1],p)==rank)
                        axis=1 if wall in ('E','W') else 0
                        a,b=joint.bounds(first),joint.bounds(f[1])
                        self.assertAlmostEqual(max(a[axis]-b[axis+2],b[axis]-a[axis+2]),.04)
                    self.assertTrue(all(not joint.relation_errors({'bed':f[1],'table':p},f[-1]) for p in poses))
                    self.assertEqual(f,before)

    def test_specialized_points_keep_original_side_first(self):
        table,parent,plan,request,candidate,_=self.fixture()
        pose=dict(table,dimensions_m=candidate['dimensions_m'],canonical_front_axis='+Y')
        points=functional.specialized_points(table,pose,{'bed':parent},[.105,.105,4.895,4.895],
            [.305,.355],[4.695,4.645],joint.bounds,joint.front_vector)
        self.assertGreater(len(points),2)
        self.assertLess(points[0][0],parent['center_xy_m'][0])
        self.assertTrue(any(p[0]>parent['center_xy_m'][0] for p in points))

    def test_nonautomatic_or_explicit_relation_remains_one_sided(self):
        for change in ('manual','wrong_parent','not_best_effort','truthy_not_boolean','explicit_side'):
            f=list(self.fixture())
            if change=='manual':f[0].pop('requirements')
            elif change=='wrong_parent':f[0]['requirements']['automatic_front_target_entity_id']='other'
            elif change=='not_best_effort':f[0]['requirements']['best_effort_furnishing']=False
            elif change=='truthy_not_boolean':f[0]['requirements']['best_effort_furnishing']='true'
            else:f[0]['layout_relation']='nightstand_on_left_back_flush_with_bed_head_wall'
            with self.subTest(change=change):
                poses=self.poses(f)
                self.assertEqual(len(poses),1)
                self.assertEqual(self.side_rank(f[0],f[1],poses[0]),0)

    def test_real_structure_pruning_blocks_old_side_but_keeps_opposite_side(self):
        f=self.fixture()
        f[2]['_door_swing_keepouts']=[dict(bbox_m=[[.8,4.2,0.],[1.6,4.95,2.]],portal_id='door',kind='door_swing')]
        manual=copy.deepcopy(f)
        manual[0].pop('requirements')
        self.assertEqual(self.poses(manual),[])
        poses=self.poses(f)
        self.assertGreater(len(poses),1)
        self.assertTrue(all(self.side_rank(f[0],f[1],p)==1 for p in poses))
        self.assertFalse(joint.structure_pose_blocked(poses[0],f[2]))
        self.assertEqual(joint.placement_errors(poses[0],{'bed':f[1]},f[2],f[-1]),[])
        f[2]['_door_swing_keepouts'].append(dict(bbox_m=[[3.4,4.2,0.],[4.2,4.95,2.]],portal_id='other',kind='door_swing'))
        self.assertEqual(self.poses(f),[])

    def test_fixed_pose_cannot_use_automatic_alternate_to_escape_structure_or_pin(self):
        f=self.fixture()
        preferred=dict(f[0],asset_id='table-source',center_xy_m=[1.26,4.645],yaw_deg=180.)
        f[3]['search_constraints']=dict(schema='rhg.search-constraints.v1',fixed_entities=[preferred])
        constraint=RepairConstraints(f[3])
        poses=self.poses(f,constraint)
        self.assertEqual(len(poses),1)
        self.assertEqual(poses[0]['center_xy_m'],preferred['center_xy_m'])
        self.assertEqual(constraint.assignment_errors({'table':poses[0]}),[])
        self.assertGreater(len(self.poses(f)),2)
        backup=next(p for p in self.poses(f) if self.side_rank(f[0],f[1],p)==1)
        self.assertEqual(constraint.assignment_errors({'table':backup})[0]['reason'],'repair_fixed_pose_changed')
        f[2]['_door_swing_keepouts']=[dict(bbox_m=[[.8,4.2,0.],[1.6,4.95,2.]],portal_id='door',kind='door_swing')]
        self.assertEqual(self.poses(f,constraint),[])

    def test_alternate_still_respects_declared_nogood_and_other_furniture_collision(self):
        f=self.fixture()
        self.assertGreater(len(self.poses(f)),2)
        alternate=next(p for p in self.poses(f) if self.side_rank(f[0],f[1],p)==1)
        f[3]['search_constraints']=dict(schema='rhg.search-constraints.v1',nogoods=[dict(code='no-backup',entities=[alternate])])
        errors=RepairConstraints(f[3]).assignment_errors({'table':alternate})
        self.assertEqual(errors[0]['reason'],'repair_joint_nogood')
        obstacle=dict(alternate,entity_id='obstacle')
        errors=joint.placement_errors(alternate,{'bed':f[1],'obstacle':obstacle},f[2],f[-1])
        self.assertIn('furniture_collision',[e['reason'] for e in errors])

if __name__=='__main__':unittest.main()
