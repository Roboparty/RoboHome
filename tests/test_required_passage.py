import copy,sys,unittest
from pathlib import Path
ROOT=(Path(__file__).resolve().parents[1] / 'src')
sys.path[:0]=[str(ROOT/'engine/source/scripts/internal/scene_generation/real_assets'),str(ROOT)]
import passability
from required_passage import RequiredPassage
from shapely.geometry import box

def fixture():
    plan=dict(rooms=[dict(room_id='alpha',bounds_m=[0,0,4,4]),dict(room_id='beta',bounds_m=[4,0,8,4])],
      doors=[dict(door_id='outside',room_ids=['alpha'],wall_orientation='V',wall_line_m=0,door_interval_m=[1.5,2.5]),
             dict(door_id='join',room_ids=['alpha','beta'],wall_orientation='V',wall_line_m=4,door_interval_m=[1.5,2.5])])
    shell=dict(floor_mesh_bounds={'floor':[[0,0,-.1],[8,4,0]]},
      wall_mesh_bounds={'low':[[3.9,0,0],[4.1,1.5,3]],'high':[[3.9,2.5,0],[4.1,4,3]]})
    return plan,shell

def body(eid='blocker',bbox=(3.1,1.1,3.8,2.9),role='sofa',base=0,height=1,room='alpha'):
    return dict(entity_id=eid,room_id=room,role=role,base_z_m=base,dimensions_m=[bbox[2]-bbox[0],bbox[3]-bbox[1],height],
                center_xy_m=[(bbox[0]+bbox[2])/2,(bbox[1]+bbox[3])/2],bbox=bbox)

class Tests(unittest.TestCase):
    def guard(self):
        p,s=fixture();return RequiredPassage(p,s,lambda e:e['bbox'])
    def test_existing_audit_equals_shared_space(self):
        p,s=fixture()
        for rows in [[],[body()],[body(bbox=(1,1,2,2))],[body(role='rug')]]:
            fp=lambda e:box(*e['bbox'])
            self.assertEqual(passability.analyse(p,rows,fp,s),passability.analyse_space(p,passability.free_space(p,rows,fp,s)))
    def test_empty_shell_connected(self):
        g=self.guard();self.assertIsNone(g.structure_error());self.assertEqual(g.errors({}),[])
    def test_actual_blocker_not_unrelated(self):
        g=self.guard();a=body();b=body('remote',(1,.1,1.2,.3))
        e=g.errors({'blocker':a,'remote':b},room_id='alpha')[0]
        self.assertEqual(e['blocker_entity_ids'],['blocker']);self.assertIn('beta',e['unreachable_rooms'])
    def test_chair_is_obstacle_and_rug_is_not(self):
        g=self.guard();self.assertTrue(g.errors({'blocker':body(role='dining_chair')}))
        self.assertEqual(g.errors({'blocker':body(role='rug')}),[])
    def test_floor_lamp_is_not_exempted(self):
        self.assertTrue(self.guard().errors({'blocker':body(role='lamp')}))
    def test_high_object_deferred_but_complete_checked(self):
        g=self.guard();e=body(base=.8)
        self.assertEqual(g.errors({'blocker':e}),[])
        self.assertTrue(g.errors({'blocker':e},complete=True))
    def test_above_walk_band_does_not_block(self):
        self.assertEqual(self.guard().errors({'blocker':body(base=1.8)},complete=True),[])
    def test_cache_tracks_geometry(self):
        g=self.guard();e=body();g.errors({'blocker':e});g.errors({'blocker':e})
        self.assertEqual(g.hits,1)
        self.assertEqual(g.errors({'blocker':body(bbox=(.5,.5,1,1))}),[])
    def test_only_current_room_ids_in_recovery_fields(self):
        g=self.guard();e=g.errors({'blocker':body(room='beta')},room_id='alpha')[0]
        self.assertEqual(e['entity_ids'],[]);self.assertEqual(e['blocker_entity_ids'],[])
        self.assertEqual(e['cross_room_blockers'],['blocker'])
    def test_structure_failure_never_blames_furniture(self):
        p,s=fixture();s['wall_mesh_bounds']['seal']=[[3.9,1.5,0],[4.1,2.5,3]]
        g=RequiredPassage(p,s,lambda e:e['bbox']);e=g.structure_error()
        self.assertEqual(e['reason'],'required_home_passage_structure_blocked')
        self.assertEqual(e['entity_ids'],[]);self.assertFalse(e['furniture_removal_can_fix'])
    def test_no_measured_shell_no_new_hard_claim(self):
        p,s=fixture();g=RequiredPassage(p,None,lambda e:e['bbox'])
        self.assertFalse(g.enabled);self.assertEqual(g.errors({'blocker':body()}),[])
    def test_no_exterior_entrance_no_new_hard_claim(self):
        p,s=fixture();p['doors']=p['doors'][1:]
        self.assertFalse(RequiredPassage(p,s,lambda e:e['bbox']).enabled)
    def test_conflict_evidence_never_imports_cross_room_ids(self):
        import joint_layout
        err=[dict(reason='required_home_passage_blocked',entity_ids=['local'],
                  blocker_entity_ids=['local'],cross_room_blockers=['foreign'])]
        stats={};joint_layout.record_conflict_evidence(stats,'local',err,{'local'})
        self.assertEqual(stats['conflict_evidence'][0]['entity_ids'],['local'])

    def test_other_room_only_blocker_is_not_a_local_candidate_failure(self):
        g=self.guard();err=g.errors({'blocker':body(room='beta')},room_id='alpha')[0]
        self.assertEqual(err['reason'],'required_home_passage_fixed_context_blocked')
        self.assertFalse(err['local_recovery_allowed'])
        self.assertEqual(err['entity_ids'],[])

    def test_empty_shell_fatal_writes_structured_report(self):
        import joint_layout,json,tempfile,os
        from unittest.mock import patch
        plan,shell=fixture();plan['wall_height_m']=3.
        shell['wall_mesh_bounds']['seal']=[[3.9,1.5,0],[4.1,2.5,3]]
        shell.update(floor_plan_sha256=joint_layout.fingerprint(plan),window_glazing=[])
        e=body();manifest=dict(floor_plan=plan,entities=[e])
        request=dict(_sha256='fixture',mode='locked',task_text='fixture',search={},
            support_region_policy='legacy_vertex',floor_cover_policy='legacy',
            furniture=[dict(entity_id='blocker',asset_id='x')])
        captured=[]
        def capture(authored,measured,bounds):
            captured.append(copy.deepcopy(authored))
            return RequiredPassage(authored,measured,bounds)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'shell.json';path.write_text(json.dumps(shell))
            with patch.dict(os.environ,{'RHG_WINDOW_GEOMETRY':str(path)},clear=True),patch('required_passage.RequiredPassage',side_effect=capture):
                with self.assertRaises(joint_layout.JointLayoutFailure):
                    joint_layout.solve(manifest,[],request,tmp)
            report=json.loads((Path(tmp)/'joint_search_report.json').read_text())
            self.assertEqual(captured,[plan])  # source receipt hashes the authored plan, never internal _xxx fields
            self.assertEqual(report['status'],'required_home_passage_structure_blocked')
            self.assertEqual(report['rooms'],[])
            self.assertEqual(report['required_passage_structure_failure']['entity_ids'],[])

    def test_body_width_is_native_point_three_five(self):
        self.assertEqual(self.guard().report()['body_diameter_m'],.35)
if __name__=='__main__':unittest.main()
