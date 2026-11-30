"""Solver support contact must precede collision checks and preserve holes."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import support_regions as support
import joint_layout as joint


def quad(x0, y0, x1, y1, z):
    a, b, c, d = [x0,y0,z], [x1,y0,z], [x1,y1,z], [x0,y1,z]
    return [[a,b,c], [a,c,d]]


def fixtures(triangles=None, height=1.):
    triangles = triangles if triangles is not None else quad(-.5,-.5,.5,.5,height)
    parent = dict(entity_id='table', asset_id='table-source', role='table', room_id='room',
        center_xy_m=[0,0], yaw_deg=0, base_z_m=.2, dimensions_m=[1,1,height],
        source_support_plane_offset_m=1., _original_center=[0,0],
        contract_yaw_deg=0, _original_contract_yaw=0,
        _surface_feedback=dict(identity={'asset_id':'table-source'}, evidence_sha256=repr(triangles),
            evidence_path='measured-fixture', triangles_xyz_m=triangles,
            upward_planes=[dict(height_m=1.,area_m2=1.)]))
    hull=[[-.05,-.05],[.05,-.05],[.05,.05],[-.05,.05]]
    child=dict(entity_id='cup',asset_id='cup-source',role='cup',room_id='room',
        supported_by_entity_id='table', center_xy_m=[0,0],yaw_deg=0,
        base_z_m=1.2,dimensions_m=[.1,.1,.1],uniform_scale=1.,
        canonical_front_axis='+Y',_layout_contact_hull=hull,_layout_support_ready=True)
    return parent,child


class SupportContactTests(unittest.TestCase):
    def setUp(self):
        support._REGIONS.clear()
        support._CENTER_DOMAINS.clear()

    def test_scalar_plane_must_not_preserve_floating_or_embed_bottom(self):
        for delta in (-.0002,.0002):
            with self.subTest(delta=delta):
                parent,child=fixtures(height=1.+delta)
                before=copy.deepcopy(child)
                pose,errors=support.contact_pose(parent,child)
                self.assertEqual(errors,[])
                self.assertGreaterEqual(pose['base_z_m'],1.2+delta)
                self.assertLessEqual(pose['base_z_m']-(1.2+delta),1e-5)
                self.assertEqual(child,before)
                self.assertTrue(support.errors(parent,before))
                self.assertEqual(support.errors(parent,pose),[])
                self.assertEqual(pose['selected_support_surface']['three_dimensional_contact_tolerance_m'],1e-5)
                self.assertEqual(support.contact_pose(parent,pose)[0],pose)

    def test_hole_and_edge_cannot_be_filled_by_lateral_allowance(self):
        ring=quad(-.5,-.5,-.01,.5,1.)+quad(.01,-.5,.5,.5,1.)
        parent,child=fixtures(ring)
        self.assertTrue(support.contact_pose(parent,child)[1])
        parent,child=fixtures()
        child['center_xy_m']=[.452,0]
        self.assertTrue(support.contact_pose(parent,child)[1])

    def test_a_base_on_the_very_edge_of_the_top_is_rejected_and_a_hair_inside_is_accepted(self):
        # the cup hull is +-0.05, the top edge is at 0.5: centre 0.45 puts the base exactly on the edge. Saved meshes are float32, so the
        # saved-geometry audit would see a sliver of unsupported area there.
        margin = support.SUPPORT_EDGE_MARGIN_M
        parent, child = fixtures()
        child['center_xy_m'] = [.45, 0]
        self.assertTrue(support.contact_pose(parent, child)[1])
        child['center_xy_m'] = [.45 - margin * 0.5, 0]
        self.assertTrue(support.contact_pose(parent, child)[1])
        child['center_xy_m'] = [.45 - margin * 3, 0]
        pose, errors = support.contact_pose(parent, child)
        self.assertEqual(errors, [])
        self.assertIsNotNone(pose)

    def test_unresolved_surface_and_slope_are_rejected_not_flattened(self):
        parent,child=fixtures()
        parent['_surface_feedback']['triangles_xyz_m']=[]
        self.assertTrue(support.contact_pose(parent,child)[1])
        triangles=quad(-.5,-.5,.5,.5,1.)
        for tri in triangles:
            for v in tri:v[2]+=v[0]*.002
        parent,child=fixtures(triangles)
        self.assertTrue(support.contact_pose(parent,child)[1])

    def test_xy_selects_local_height_not_another_table_level(self):
        parent,child=fixtures(quad(-.5,-.5,0,.5,.9998)+quad(0,-.5,.5,.5,1.0002))
        for x,z in ((-.2,1.1998),(.2,1.2002)):
            child['center_xy_m']=[x,0]
            pose,errors=support.contact_pose(parent,child)
            self.assertEqual(errors,[])
            self.assertGreaterEqual(pose['base_z_m'],z)
            self.assertLessEqual(pose['base_z_m']-z,1e-5)

    def test_thin_slab_underside_and_reverse_duplicate_are_not_support_planes(self):
        top=quad(-.5,-.5,.5,.5,1.)
        underside=[list(reversed(tri)) for tri in quad(-.5,-.5,.5,.5,.998)]
        double_faces=[list(reversed(tri)) for tri in top]
        for triangles in (top+underside,top+underside+double_faces):
            with self.subTest(double_faces=len(triangles)>4):
                parent,child=fixtures(triangles)
                pose,errors=support.contact_pose(parent,child)
                self.assertEqual(errors,[])
                self.assertGreater(pose['base_z_m'],1.2)
                self.assertLessEqual(pose['support_contact_measurement']['maximum_saved_gap_bound_m'],1e-5)

    def test_downward_face_cannot_fill_a_real_support_hole(self):
        top=quad(-.5,-.5,-.01,.5,1.)+quad(.01,-.5,.5,.5,1.)
        underside=[list(reversed(tri)) for tri in quad(-.5,-.5,.5,.5,.998)]
        parent,child=fixtures(top+underside)
        self.assertTrue(support.contact_pose(parent,child)[1])

    def test_actual_contact_candidates_and_final_gate_recheck_parent_obstacles(self):
        from shapely.geometry import box
        parent,child=fixtures()
        child['_layout_contact_hull']=[[-.01,-.01],[.01,-.01],[.01,.01],[-.01,.01]]
        parent['_support_obstacles']=dict(identity={'asset_id':'table-source'},
            evidence_sha256=self.id(),evidence_path='fixture',record_id=self.id(),
            plane_height_m=1.,method='actual_native_faces',projection_wkb_hex=box(.03,-.1,.05,.1).wkb_hex)
        pose,errors=support.contact_pose(parent,child)
        self.assertEqual(errors,[])
        self.assertEqual(support.errors(parent,pose)[0]['reason'],'native_support_obstacle_intersects_prop_body')
        centers=support.feasible_centers(parent,child,[[0,0]])
        self.assertTrue(centers)
        for center in centers:
            pose,errors=support.contact_pose(parent,dict(child,center_xy_m=center))
            self.assertEqual(errors,[])
            self.assertEqual(support.errors(parent,pose),[])

    def test_positions_resolve_z_before_neighbor_collision_and_keep_inputs(self):
        parent,child=fixtures(height=1.0002)
        candidate=dict(child)
        candidate['source_support_geometry']=None
        room=dict(room_id='room',bounds_m=[-2,-2,2,2])
        plan=dict(wall_height_m=3.,wall_thickness_m=.2,doors=[],windows=[])
        request=dict(support_region_policy='mesh_union',support_policy='verify_during_assembly')
        before=copy.deepcopy((parent,child,candidate))
        poses=joint.positions(child,candidate,room,plan,{'table':parent},request)
        self.assertTrue(poses)
        self.assertTrue(all(0<p['base_z_m']-1.2002<1e-5 for p in poses))
        neighbor=dict(entity_id='neighbor',role='vase',room_id='room',center_xy_m=[0,0],
            dimensions_m=[2,2,.1],base_z_m=1.2951,yaw_deg=0)
        errors=joint.placement_errors(poses[0],{'table':parent,'neighbor':neighbor},plan,[])
        self.assertIn('furniture_collision',[e['reason'] for e in errors])
        self.assertEqual((parent,child,candidate),before)

    def test_support_chain_uses_corrected_parent_once(self):
        parent,child=fixtures(height=1.0002)
        placed,errors=support.contact_pose(parent,child)
        self.assertEqual(errors,[])
        placed.update(_surface_feedback=dict(identity={'asset_id':'cup-source'},
            evidence_sha256='cup-top',evidence_path='fixture',
            triangles_xyz_m=quad(-.05,-.05,.05,.05,.1),
            upward_planes=[dict(height_m=.1,area_m2=.1)]))
        cap=dict(child,entity_id='cap',supported_by_entity_id='cup',dimensions_m=[.02,.02,.01],
            _layout_contact_hull=[[-.01,-.01],[.01,-.01],[.01,.01],[-.01,.01]])
        cap_pose,errors=support.contact_pose(placed,cap)
        self.assertEqual(errors,[])
        self.assertGreater(cap_pose['base_z_m'],1.3002)
        self.assertLessEqual(cap_pose['base_z_m']-1.3002,2e-5)
        self.assertEqual(support.contact_pose(placed,cap_pose)[0],cap_pose)

    def test_fixed_preservation_pose_cannot_be_silently_resettled(self):
        from types import SimpleNamespace
        parent,child=fixtures(height=1.0002)
        room=dict(room_id='room',bounds_m=[-2,-2,2,2])
        plan=dict(wall_height_m=3.,wall_thickness_m=.2,doors=[],windows=[])
        request=dict(support_region_policy='mesh_union',support_policy='verify_during_assembly')
        fixed={k:child[k] for k in ('center_xy_m','base_z_m','yaw_deg')}
        poses=joint.positions(child,dict(child),room,plan,{'table':parent},request,
                              constraints=SimpleNamespace(fixed={'cup':fixed}))
        self.assertEqual(poses,[])

    def test_ancestor_updates_refresh_contact_receipt_and_recheck_neighbors_atomically(self):
        parent,child=fixtures()
        child=support.contact_pose(parent,child)[0]
        parent=dict(parent,base_z_m=.3)
        child=dict(child,base_z_m=1.3)
        updates={'table':parent,'cup':child}
        plan=dict(wall_height_m=3.,wall_thickness_m=.2,doors=[],windows=[])
        for e in updates.values():e['_inner']=[-2,-2,2,2]
        before=copy.deepcopy(updates)
        resolved,errors=joint.measured_support_updates(updates,{},plan,[])
        self.assertEqual(errors,[])
        self.assertGreater(resolved['cup']['support_contact_measurement']['base_z_world_m'],1.3)
        self.assertEqual(updates,before)
        neighbor=dict(entity_id='neighbor',role='vase',room_id='room',center_xy_m=[0,0],
            dimensions_m=[.1,.1,.1],base_z_m=1.35,yaw_deg=0)
        resolved,errors=joint.measured_support_updates(updates,{'neighbor':neighbor},plan,[])
        self.assertIsNone(resolved)
        self.assertIn('furniture_collision',[e['reason'] for e in errors])
        self.assertEqual(updates,before)

    def test_unrepresentable_vertical_precision_is_rejected_not_clamped(self):
        parent,child=fixtures()
        parent['base_z_m']=100.
        pose,errors=support.contact_pose(parent,child)
        self.assertIsNone(pose)
        self.assertEqual(errors[0]['reason'],'actual_support_float32_precision_exceeds_contact_tolerance')

    def test_ancestor_updates_require_actual_triangles(self):
        parent,child=fixtures()
        parent['_surface_feedback']['triangles_xyz_m']=[]
        for e in (parent,child):e['_inner']=[-2,-2,2,2]
        resolved,errors=joint.measured_support_updates({'table':parent,'cup':child},{},
            dict(wall_height_m=3.,doors=[],windows=[]),[])
        self.assertIsNone(resolved)
        self.assertTrue(errors)

    def test_solver_completion_cannot_commit_neighbor_collision(self):
        a=dict(entity_id='a',asset_id='a',role='lamp',room_id='room',center_xy_m=[1,1],
               dimensions_m=[.2,.2,.2],yaw_deg=0,base_z_m=0)
        b=dict(a,entity_id='b',asset_id='b',center_xy_m=[2,2])
        manifest=dict(entities=[a,b],floor_plan=dict(rooms=[dict(room_id='room',bounds_m=[0,0,4,4])],
            wall_height_m=3.,wall_thickness_m=.2))
        request=dict(schema='rhg.scene_request.v1',mode='pool',task_text='Native contact regression',
            _sha256='a'*64,furniture=[dict(entity_id=e['entity_id'],candidate_asset_ids=[e['asset_id']]) for e in (a,b)],
            search=dict(grid_step_m=.4,max_nodes_per_room=50,max_seconds_per_room=5),
            support_region_policy='mesh_union',floor_cover_policy='measured_support',functional_layout_policy='legacy')
        identity=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        candidates=[dict(asset_id=e['asset_id'],category='lamp',dimensions_m=e['dimensions_m'],
            canonical_front_axis='+Y',units='m',up_axis='Z',canonical_transform=identity,
            asset_sha256=e['entity_id']*64,runtime_sha256=e['entity_id']*64,
            pool_candidate_key=e['entity_id'],source_geometry_probe_key='fixture',
            probe_implementation_sha256='fixture',source_dependency_sha256={'fixture':'c'*64},
            provisional_geometry_dimensions=False,
            prepared_source_frame_contract=dict(canonical_front_axis='+Y',units='m',up_axis='Z')) for e in (a,b)]
        def overlap(assigned,*args):
            updated=copy.deepcopy(assigned)
            updated['b']['center_xy_m']=list(updated['a']['center_xy_m'])
            return updated,None
        with tempfile.TemporaryDirectory() as directory, patch('floor_cover_layout.resolve',side_effect=overlap):
            with self.assertRaises(joint.JointLayoutFailure):
                joint.solve(manifest,candidates,request,Path(directory))


if __name__=='__main__':
    unittest.main()
