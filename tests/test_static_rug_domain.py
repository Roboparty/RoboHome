import copy
import unittest
from static_rug_domain import rectangle_cover, prove_empty, first_proven_rug_failure
import joint_layout as j


def fixture():
    e=dict(entity_id='rug',role='rug',room_id='living',base_z_m=0,yaw_deg=0,center_xy_m=[2.5,2.5])
    c=dict(asset_id='large',pool_candidate_key='large_record',dimensions_m=[4.,4.,.02],canonical_front_axis='+Y')
    room=dict(room_id='living',bounds_m=[0,0,5,5])
    plan=dict(rooms=[room],wall_thickness_m=.2)
    shell=dict(floor_plan_sha256='plan',floor_mesh_bounds={'floor__living':[[0,0,0],[5,5,0]]},
               wall_mesh_bounds={'wall':[[0,0,0],[5,.2,3]]},door_swing_keepouts=[])
    request=dict(mode='pool',furniture=[dict(entity_id='rug',candidate_asset_ids=['large'],candidate_record_ids=['large_record'])])
    return e,c,room,plan,shell,request


def opening(plan, room):
    return [('door',[2,2,3,3])]


class StaticRugDomainTests(unittest.TestCase):
    def proof(self, changes=None):
        e,c,r,p,s,q=fixture()
        if changes: changes(e,c,r,p,s,q)
        return prove_empty(e,c,r,p,s,j.bounds,opening,floor_plan_sha256='plan')

    def test_union_tiles_complete_domain(self):
        self.assertIsNotNone(rectangle_cover([0,0,2,2],[[0,0,1,2],[1,0,2,1],[1,1,2,2]]))

    def test_tiny_gap_is_not_coverage(self):
        self.assertIsNone(rectangle_cover([0,0,2,2],[[0,0,1,2],[1+1e-12,0,2,2]]))

    def test_boundary_is_not_ignored(self):
        self.assertIsNone(rectangle_cover([0,0,2,2],[[0,0,2-1e-12,2]]))

    def test_degenerate_domain_still_requires_cover(self):
        self.assertIsNone(rectangle_cover([1,0,1,0],[]))
        self.assertIsNotNone(rectangle_cover([1,0,1,0],[[0,0,1,1]]))

    def test_interval_algorithm_matches_independent_union(self):
        import random
        from shapely.geometry import box
        from shapely.ops import unary_union
        rng=random.Random(175)
        for _ in range(250):
            rows=[]
            for __ in range(rng.randrange(1,12)):
                x=sorted(rng.sample(range(-2,7),2));y=sorted(rng.sample(range(-2,7),2))
                rows.append([x[0],y[0],x[1],y[1]])
            expected=unary_union([box(*b) for b in rows]).covers(box(0,0,4,4))
            self.assertEqual(rectangle_cover([0,0,4,4],rows) is not None,expected)

    def test_all_native_rotations_and_margins(self):
        proof=self.proof()
        self.assertEqual(len(proof['rotations']),4)
        self.assertGreater(proof['covered_overlap_area_lower_bound_m2'],proof['native_overlap_area_threshold_m2'])

    def test_small_rug_preserved(self):
        self.assertIsNone(self.proof(lambda e,c,*_:c.update(dimensions_m=[.5,.5,.02])))

    def test_noncardinal_preference_is_unknown(self):
        self.assertIsNone(self.proof(lambda e,*_:e.update(yaw_deg=45)))

    def test_native_rounded_angle_policy(self):
        self.assertIsNotNone(self.proof(lambda e,*_:e.update(yaw_deg=.000001)))

    def test_wrong_plan_hash_unknown(self):
        self.assertIsNone(self.proof(lambda e,c,r,p,s,q:s.update(floor_plan_sha256='wrong')))

    def test_no_measured_shell_unknown(self):
        self.assertIsNone(self.proof(lambda e,c,r,p,s,q:s.clear()))

    def test_measured_floor_mismatch_unknown(self):
        self.assertIsNone(self.proof(lambda e,c,r,p,s,q:s['floor_mesh_bounds'].update(floor__living=[[0,0,0],[4,5,0]])))

    def test_supported_or_raised_rug_unknown(self):
        for update in [dict(support_entity_id='sofa'),dict(base_z_m=.2)]:
            self.assertIsNone(self.proof(lambda e,*_:e.update(update)))

    def test_wall_aligned_rug_is_unknown(self):
        self.assertIsNone(self.proof(lambda e,*_:e.update(layout_relation='back_against_wall')))

    def test_unknown_layout_kind_keeps_original_solver(self):
        self.assertIsNone(self.proof(lambda e,*_:e.update(_layout_kind='other')))

    def test_missing_candidate_keeps_original_solver(self):
        e,c,r,p,s,q=fixture()
        self.assertIsNone(first_proven_rug_failure([e],[],q,p,s,j.bounds,opening,floor_plan_sha256='plan'))

    def test_nan_dimensions_unknown(self):
        self.assertIsNone(self.proof(lambda e,c,*_:c.update(dimensions_m=[float('nan'),4,.02])))

    def test_no_door_obstacle_never_rejects_fitting_rug(self):
        e,c,r,p,s,q=fixture()
        self.assertIsNone(prove_empty(e,c,r,p,s,j.bounds,lambda *_:[],floor_plan_sha256='plan'))

    def test_swing_only_at_valid_vertical_height(self):
        e,c,r,p,s,q=fixture()
        s['door_swing_keepouts']=[dict(door_id='door',bbox_m=[[2,2,1],[3,3,2]])]
        self.assertIsNone(prove_empty(e,c,r,p,s,j.bounds,lambda *_:[],floor_plan_sha256='plan'))
        s['door_swing_keepouts'][0]['bbox_m'][0][2]=0
        self.assertIsNotNone(prove_empty(e,c,r,p,s,j.bounds,lambda *_:[],floor_plan_sha256='plan'))

    def test_missing_record_and_valid_alternative_keep_domain(self):
        e,c,r,p,s,q=fixture()
        run=lambda rows:first_proven_rug_failure([e],rows,q,p,s,j.bounds,opening,floor_plan_sha256='plan')
        self.assertIsNotNone(run([c]))
        q['furniture'][0]['candidate_record_ids'].append('missing')
        self.assertIsNone(run([c]))
        small=dict(c,pool_candidate_key='missing',dimensions_m=[.5,.5,.02])
        self.assertIsNone(run([c,small]))

    def test_original_record_pin_conflict_is_not_bypassed(self):
        e,c,r,p,s,q=fixture();q['furniture'][0]['record_id']='other'
        self.assertIsNone(first_proven_rug_failure([e],[c],q,p,s,j.bounds,opening,floor_plan_sha256='plan'))

    def test_fixed_context_uses_existing_solver(self):
        e,c,r,p,s,q=fixture()
        self.assertIsNone(first_proven_rug_failure([e],[c],q,p,s,j.bounds,opening,floor_plan_sha256='plan',fixed_entity_ids=['sofa']))

    def test_actual_recovery_changes_only_rug_preserves_sofa(self):
        import layout_recovery as recovery
        e,c,r,p,s,q=fixture()
        sofa=dict(entity_id='sofa',room_id='living',role='sofa')
        original=dict(entities=[e,sofa],furniture=[dict(entity_id='rug'),dict(entity_id='sofa')])
        selected=copy.deepcopy(original)
        for row in selected['furniture']:
            row.update(candidate_asset_ids=[row['entity_id']+'_a'],candidate_record_ids=[row['entity_id']+'_r'])
        report=dict(status='infeasible_on_declared_pose_grid',passed=False,completed_room_assignments={},
                    rooms=[dict(room_id='living',passed=False,budget_exhausted=False,
                       conflict_evidence=[dict(entity_ids=['rug'],reason='static_rug_structure_blocked',count=1)])])
        domains={'rug':['rug_a','rug_b'],'sofa':['sofa_a','sofa_b']}
        plan=recovery.plan_recovery(original,selected,report,domains,{})
        self.assertEqual(plan['status'],'retry_same_style_function_pool')
        self.assertEqual(plan['changed_entity_id'],'rug')
        self.assertIn('sofa',plan['retained_records'])
        self.assertNotIn('layout_omitted_entity_ids',plan)
        self.assertEqual(original['furniture'],[dict(entity_id='rug'),dict(entity_id='sofa')])
        original['furniture'][0]['asset_id']='rug_a'
        plan=recovery.plan_recovery(original,selected,report,domains,{})
        self.assertNotIn(plan.get('changed_entity_id'),['rug','sofa'])


if __name__=='__main__':unittest.main()
