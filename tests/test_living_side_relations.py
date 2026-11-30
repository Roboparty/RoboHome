import copy
import math
import pytest
from test_residential_group_search import joint, piece, plan
import adaptive_relations as ar
import residential_soft_layout as soft

def group(yaw=0):
    sofa=piece('sofa','sofa',(3,3),(2.6,1,.9),yaw=yaw)
    f=joint.front_vector(sofa);t=(-f[1],f[0])
    def at(forward,lateral):return [3+forward*f[i]+lateral*t[i] for i in (0,1)]
    return sofa,at

@pytest.mark.parametrize('yaw',[0,90,180,270])
def test_side_table_and_floor_plant_prefer_seat_row_ends(yaw):
    sofa,at=group(yaw)
    for role in ('side_table','plant'):
        side=piece('s',role,at(0,1.7),(.5,.5,.6),yaw=yaw)
        middle=dict(side,center_xy_m=at(1.1,0))
        assert ar.penalty(side,{'sofa':sofa},[0,0,6,6],joint.bounds,joint.front_vector)<ar.penalty(middle,{'sofa':sofa},[0,0,6,6],joint.bounds,joint.front_vector)
        points=ar.points(side,{'sofa':sofa},[0,0,6,6],joint.bounds,joint.front_vector)
        assert 0<len(points)<=6
        f=joint.front_vector(sofa);t=(-f[1],f[0])
        lateral=[sum((p[i]-3)*t[i] for i in (0,1)) for p in points]
        assert min(lateral)<-1.3 and max(lateral)>1.3

@pytest.mark.parametrize('yaw',[0,90,180,270])
def test_coffee_long_edge_parallel_to_seat_row(yaw):
    sofa,at=group(yaw)
    good=piece('coffee','coffee_table',at(1.5,0),(1.2,.6,.4),yaw=yaw)
    bad=dict(good,yaw_deg=yaw+90)
    assert ar.penalty(good,{'sofa':sofa},[0,0,6,6],joint.bounds,joint.front_vector)<ar.penalty(bad,{'sofa':sofa},[0,0,6,6],joint.bounds,joint.front_vector)

def test_square_table_and_bedside_and_supported_plant_are_not_forced():
    sofa,at=group()
    square=piece('c','coffee_table',at(1.5,0),(.8,.8,.4))
    assert ar.penalty(square,{'s':sofa},[0,0,6,6],joint.bounds,joint.front_vector)==pytest.approx(ar.penalty(dict(square,yaw_deg=90),{'s':sofa},[0,0,6,6],joint.bounds,joint.front_vector))
    for extra,role in [({'_layout_kind':'bedside'},'side_table'),({'supported_by_entity_id':'coffee'},'plant')]:
        p=piece('other',role,at(1.1,0),**extra)
        assert ar.points(p,{'s':sofa},[0,0,6,6],joint.bounds,joint.front_vector)==[]

def test_completed_room_scores_new_relations_and_legacy_optout():
    sofa,at=group();table=piece('c','coffee_table',at(1.5,0),(1.2,.6,.4))
    side=piece('side','side_table',at(0,1.7),(.5,.5,.6))
    bad=dict(side,center_xy_m=at(1.1,0));p=plan((6,6))
    cfg=soft.validate_config({'adaptive_relations':True})
    score=lambda s,c:soft.room_penalty({'sofa':sofa,'c':table,'side':s},'r',p,c,joint.bounds,joint.front_vector)
    assert score(side,cfg)['weighted']<score(bad,cfg)['weighted']
    assert score(side,soft.validate_config({}))==score(bad,soft.validate_config({}))

def test_actual_native_positions_prefer_parallel_table_and_both_side_candidates():
    sofa,at=group();p=plan((6,6))
    req={'search':{'grid_step_m':.4,'residential_soft_layout':{'adaptive_relations':True}},'support_region_policy':'legacy_vertex','floor_cover_policy':'legacy'}
    coffee=piece('c','coffee_table',at(1.5,0),(1.2,.6,.4),yaw=90)
    poses=joint.positions(coffee,coffee,p['rooms'][0],p,{'sofa':sofa},req)
    b=joint.bounds(poses[0]);assert b[2]-b[0]>b[3]-b[1]
    side=piece('side','side_table',at(1.1,0),(.5,.5,.6))
    poses=joint.positions(side,side,p['rooms'][0],p,{'sofa':sofa},req)
    b=joint.bounds(poses[0]);assert b[0]>=4.3 or b[2]<=1.7
    # Existing domains remain reachable; no hard layout constraint is added.
    assert any(abs(pose['center_xy_m'][0]-3)<.01 for pose in poses)


def test_relative_candidates_translate_and_do_not_force_too_small_room():
    sofa,at=group(90);side=piece('side','side_table',at(0,1.7),(.5,.5,.6))
    before=ar.points(side,{'s':sofa},[0,0,6,6],joint.bounds,joint.front_vector)
    offset=[13,-7];moved=dict(sofa,center_xy_m=[3+v for v in offset])
    after=ar.points(side,{'s':moved},[13,-7,19,-1],joint.bounds,joint.front_vector)
    assert len(before)==len(after)
    for a,b in zip(before,after):assert [b[i]-a[i] for i in (0,1)]==pytest.approx(offset)
    assert ar.points(side,{'s':sofa},[2.4,1.7,3.6,4.3],joint.bounds,joint.front_vector)==[]


def test_fixed_table_pose_is_preserved_even_if_perpendicular():
    sofa,at=group();p=plan((6,6));coffee=piece('c','coffee_table',at(1.5,0),(1.2,.6,.4),yaw=90)
    req={'search':{'residential_soft_layout':{'adaptive_relations':True}}}
    class Constraints:fixed={'c':coffee}
    poses=joint.positions(coffee,coffee,p['rooms'][0],p,{'s':sofa},req,Constraints())
    assert poses and all(x['yaw_deg']==90 for x in poses)
    assert all(x['center_xy_m']==coffee['center_xy_m'] for x in poses)
