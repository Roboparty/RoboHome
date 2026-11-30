import sys, copy
from pathlib import Path
P=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0,str(P))
import adaptive_relations as adaptive
import residential_soft_layout as soft

def box(p):
 x,y=p['center_xy_m'];w,d=p['size'];return [x-w/2,y-d/2,x+w/2,y+d/2]
def front(p):return p['front']
def plan(side='S'):
 return dict(rooms=[dict(room_id='r',room_type='master_bedroom',bounds_m=[-.1,-.1,4.1,4.7])],wall_thickness_m=.2,
  windows=[dict(window_id='window',room_id='r',side=side,wall_orientation='H',wall_line_m=-.1 if side=='S' else 4.7,window_interval_m=[.8,3.0])],doors=[])
def pose(eid,role,x,y,w,d,f,**kw):return dict(entity_id=eid,role=role,room_id='r',center_xy_m=[x,y],size=[w,d],front=f,base_z_m=0.,**kw)
def rows(north=True):
 cy=4.6-.6-.75-.75 if north else .6+.75+.75
 return {'bed':pose('bed','bed',1,cy,2,1.5,[1,0]),'cab':pose('cab','wardrobe',1.4,4.3 if north else .3,2.8,.6,[0,-1] if north else [0,1])}
def test_storage_faces_into_room_from_wall_opposite_south_window():
 rs=rows();good=rs['cab'];bad=pose('cab','wardrobe',3.7,3.2,.6,2.8,[-1,0])
 assert adaptive.penalty(good,rs,[0,0,4,4.6],box,front,plan()) < adaptive.penalty(bad,rs,[0,0,4,4.6],box,front,plan())
def test_north_window_requires_south_wardrobe_preference():
 rs=rows(False);wrong=rows(True)['cab']
 assert adaptive.penalty(rs['cab'],rs,[0,0,4,4.6],box,front,plan('N')) < adaptive.penalty(wrong,rs,[0,0,4,4.6],box,front,plan('N'))
def test_wardrobe_side_edge_follows_bed_head_wall():
 rs=rows();right=dict(rs['cab'],center_xy_m=[2.6,4.3])
 assert adaptive.penalty(rs['cab'],rs,[0,0,4,4.6],box,front,plan()) < adaptive.penalty(right,rs,[0,0,4,4.6],box,front,plan())
def test_bed_position_is_scored_from_wardrobe_front():
 rs=rows();bad=dict(rs['bed'],center_xy_m=[1,1.2])
 assert adaptive.penalty(rs['bed'],rs,[0,0,4,4.6],box,front,plan()) < adaptive.penalty(bad,rs,[0,0,4,4.6],box,front,plan())
def test_complete_bad_bedroom_is_not_zero_penalty():
 rs=rows();rs['cab']=pose('cab','wardrobe',3.7,3.2,.6,2.8,[-1,0])
 score=soft.room_penalty(rs,'r',plan(),soft.validate_config({'adaptive_relations':True}),box,front)
 assert score['weighted']>0
 assert score['terms']['bedroom_wardrobe_wall']>0
 improvement=soft.RoomImprovement(soft.validate_config({'adaptive_relations':True}),'r');improvement.consider(rs,{},score,1,0)
 assert improvement.stop_reason(1,0) is None

def test_bedside_four_cm_beats_twenty_cm_gap():
 rs=rows();cy=rs['bed']['center_xy_m'][1]
 near=pose('n','side_table',.2,cy+.75+.04+.25,.4,.5,[1,0],layout_relation='nightstand_back_flush_with_bed_head_wall',front_target_entity_id='bed')
 far=dict(near,center_xy_m=[.2,near['center_xy_m'][1]+.16])
 assert adaptive.penalty(near,rs,[0,0,4,4.6],box,front,plan())<adaptive.penalty(far,rs,[0,0,4,4.6],box,front,plan())
def test_bed_candidates_include_measured_cabinet_front_offset():
 rs=rows(False);p=rs['bed'];points=adaptive.points(p,{'cab':rs['cab']},[0,0,4,4.6],box,front,plan('N'))
 assert any(abs(q[0]-1)<1e-8 and abs(q[1]-2.1)<1e-8 for q in points)
 assert len(points)<=14

def test_final_scoring_includes_storage_when_request_role_is_cabinet():
 rs=rows();rs['cab']=dict(rs['cab'],role='cabinet',category='wardrobe',center_xy_m=[3.7,3.2],size=[.6,2.8],front=[-1,0])
 assert soft.room_penalty(rs,'r',plan(),soft.validate_config({'adaptive_relations':True}),box,front)['weighted']>0


def test_native_bedroom_group_keeps_cabinet_opposite_both_window_sides():
    import joint_layout as joint
    from test_storage_access import StorageAccessTests
    helper=StorageAccessTests()
    for window_side,wanted in [('S','N'),('N','S')]:
        pl=plan(window_side);pl['wall_height_m']=3.
        room=pl['rooms'][0]
        cabinet=dict(entity_id='cab',role='cabinet',category='wardrobe',binding_semantic_key='wardrobe',room_id='r',center_xy_m=[2,2],yaw_deg=0,base_z_m=0,wall_anchor='N')
        bed=dict(entity_id='bed',role='bed',room_id='r',center_xy_m=[2,2],yaw_deg=0,base_z_m=0,layout_relation='headboard_against_wall_not_access_side',_adaptive_relations=True)
        nights=[dict(entity_id='n'+str(i),role='side_table',category='nightstand',room_id='r',center_xy_m=[2,2],yaw_deg=0,base_z_m=0,
                     front_target_entity_id='bed',layout_relation='nightstand_back_flush_with_bed_head_wall',
                     requirements={'best_effort_furnishing':True,'automatic_front_target_entity_id':'bed'}) for i in range(2)]
        req=dict(search={'grid_step_m':.4,'residential_soft_layout':{'adaptive_relations':True}},support_region_policy='legacy_vertex',floor_cover_policy='legacy',furniture=[{'entity_id':e['entity_id']} for e in [cabinet,bed,*nights]])
        rels=joint.compile_relations([cabinet,bed,*nights],req)
        candidate,obs=helper.fixture();obs['canonical_bounds_xyz_m']=[[-1.4,-.3,0],[1.4,.3,2]]
        candidate=helper.certify(candidate,obs);candidate['dimensions_m']=[2.8,.6,2]
        choices=joint.positions(cabinet,candidate,room,pl,{},req)
        valid=[p for p in choices if not joint.placement_errors(p,{},pl,rels)]
        assert valid and valid[0]['wall_anchor']==wanted
        assigned={'cab':valid[0]}
        choices=joint.positions(bed,dict(asset_id='b',dimensions_m=[1.5,2,1],canonical_front_axis='+Y'),room,pl,assigned,req)
        valid=[p for p in choices if not joint.placement_errors(p,assigned,pl,rels)]
        assert valid and valid[0]['wall_anchor']=='W'
        assigned['bed']=valid[0]
        for n in nights:
            choices=joint.positions(n,dict(asset_id='n',dimensions_m=[.45,.5,.5],canonical_front_axis='+Y'),room,pl,assigned,req)
            valid=[p for p in choices if not joint.placement_errors(p,assigned,pl,rels)]
            assert valid
            assigned[n['entity_id']]=valid[0]
        assert joint.relation_errors(assigned,rels)==[]
        from bedroom_relations import audit
        report=audit(list(assigned.values()),assigned['bed']['_inner'],joint.bounds,joint.front_vector,pl)
        assert report['wardrobe_target_wall']==wanted
        assert report['relations_met'],report
        # The certificate only relaxes the end-corner access proxy.
        # Remove it and the original access rejection must still apply.
        near=max(nights,key=lambda n:assigned[n['entity_id']]['center_xy_m'][1]) if wanted=='N' else min(nights,key=lambda n:assigned[n['entity_id']]['center_xy_m'][1])
        trial=assigned[near['entity_id']]
        rest={k:v for k,v in assigned.items() if k!=near['entity_id']}
        plain=copy.deepcopy(rest);plain['cab'].pop('storage_access_certificate')
        assert any(e['reason']=='existing_functional_access' for e in joint.placement_errors(trial,plain,pl,rels))
        collide=dict(trial,center_xy_m=[trial['center_xy_m'][0],assigned['cab']['center_xy_m'][1]])
        assert any(e['reason']=='furniture_collision' for e in joint.placement_errors(collide,rest,pl,rels))

def test_real_solver_selects_wardrobe_before_bed_for_adaptive_bedroom():
    """Exercise solve's real dependency/priority choice, not hand ordered poses.

    Candidate admission is isolated here; this is an ordering regression and
    does not assert physical qualification of the synthetic source records.
    """
    import tempfile
    from unittest.mock import patch
    import joint_layout as joint
    es=[dict(entity_id='bed',role='bed',category='bed',room_id='r',center_xy_m=[2,2],yaw_deg=0),
        dict(entity_id='cab',role='cabinet',category='wardrobe',binding_semantic_key='wardrobe',room_id='r',center_xy_m=[2,3],yaw_deg=0)]
    manifest=dict(entities=es,floor_plan=plan())
    candidates=[dict(asset_id=e['entity_id'],pool_candidate_key=e['entity_id'],dimensions_m=[1,1,1],canonical_front_axis='+Y') for e in es]
    request=dict(mode='pool',task_text='Ordering fixture',_sha256='ordering-fixture',search=dict(max_nodes_per_room=20,max_seconds_per_room=2,
        residential_soft_layout=dict(adaptive_relations=True)),support_region_policy='legacy_vertex',floor_cover_policy='legacy',
        furniture=[dict(entity_id=e['entity_id'],candidate_asset_ids=[e['entity_id']]) for e in es])
    observed=[]
    class OrderingObserved(Exception):pass
    def first_positions(entity,*args,**kwargs):
        observed.append(entity['entity_id'])
        raise OrderingObserved()
    with tempfile.TemporaryDirectory() as output:
        with patch('bind_fixed_layout.prepared_candidate',return_value=True),patch('bind_fixed_layout.semantic_match',return_value=True),patch.object(joint,'candidate_suitability',return_value=None),patch.object(joint,'requires_qualified_front',return_value=False),patch.object(joint,'dimension_reason',return_value=None),patch.object(joint,'annotation_blocker_reason',return_value=None),patch.object(joint,'positions',side_effect=first_positions):
            try:joint.solve(manifest,candidates,request,output)
            except OrderingObserved:pass
    assert observed==['cab'],observed
