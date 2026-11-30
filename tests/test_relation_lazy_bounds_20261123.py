"""Bounds are evaluated only for relation decisions that use footprint geometry."""
import math
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

CODE = (Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(CODE), str(CODE.parent)]
from functional_layout import relation_failure


def pose(eid, xy=(0.,0.), role='sofa', **kw):
    return dict(entity_id=eid, center_xy_m=list(xy), role=role,
                dimensions_m=[1.,1.,1.], wall_anchor='N', **kw)


def front(p):
    angle=math.radians(p.get('yaw_deg',0.))
    return [math.cos(angle),math.sin(angle)]


def forbidden_bounds(_):
    raise AssertionError('This relation decision does not need footprint bounds')


@pytest.mark.parametrize('kind',['faces','near','distance','in_front_of','inset','unknown'])
def test_plain_relations_leave_geometry_to_their_actual_evaluator(kind):
    assert relation_failure(dict(kind=kind),pose('a'),pose('b',(2.,0.)),{},forbidden_bounds,front) is None


@pytest.mark.parametrize('yaw,failed',[(0.,False),(5.,False),(5.0001,True),(180.,True)])
def test_aligned_front_preserves_angle_boundary_without_bounds(yaw,failed):
    assert relation_failure(dict(kind='aligned_front'),pose('a',yaw_deg=yaw),pose('b'),{},forbidden_bounds,front) is failed


@pytest.mark.parametrize('xy,z,failed',[((.3,0.),.995,False),((.300001,0.),1.,True),((0.,0.),.994999,True)])
def test_above_keeps_position_and_height_thresholds_without_bounds(xy,z,failed):
    assert relation_failure(dict(kind='above'),pose('a',xy,base_z_m=z),pose('b'),{},forbidden_bounds,front) is failed


@pytest.mark.parametrize('xy,failed',[((-1.,0.),False),((1.,0.),True)])
def test_opposite_seats_uses_parent_vectors_without_bounds(xy,failed):
    assert relation_failure(dict(kind='opposite_seats',target='table'),pose('a',(1.,0.)),pose('b',xy),
                            {'table':pose('table')},forbidden_bounds,front) is failed


def test_seat_facing_center_needs_no_footprint():
    a=pose('chair',role='dining_chair'); b=pose('table',(2.,0.),role='dining_table')
    assert relation_failure(dict(kind='faces'),a,b,{},forbidden_bounds,front) is False


@pytest.mark.parametrize('box,failed',[([2.,-1.,4.,5.],False),([2.,1.,4.,5.],True)])
def test_seat_ray_fallback_only_reads_target_footprint(box,failed):
    a=pose('chair',role='dining_chair'); b=pose('table',(3.,2.),role='dining_table')
    measured=Mock(return_value=box)
    assert relation_failure(dict(kind='faces'),a,b,{},measured,front) is failed
    measured.assert_called_once_with(b)


@pytest.mark.parametrize('kind,ab,bb,failed',[
    ('chair_at_target',[0.,0.,1.,1.],[1.2,0.,2.,1.],False),
    ('chair_at_target',[0.,0.,1.,1.],[1.200001,0.,2.,1.],True),
    ('bedside',[0.,0.,1.,1.],[1.2,0.,2.,1.],False),
    ('bedside',[0.,0.,1.,1.],[1.2,0.,2.,1.040001],True),
    ('bed_foot',[0.,0.,1.,1.],[0.,2.,1.,3.],False),
    ('bed_foot',[0.,0.,1.,1.],[.800001,2.,2.,3.],True),
    ('under_center',[-1.,-1.,1.,1.],[-2.,-2.,2.,2.],False),
    ('under_center',[.000001,0.,1.,1.],[-2.,-2.,2.,2.],True),
])
def test_geometric_relations_keep_their_existing_bounds_and_thresholds(kind,ab,bb,failed):
    a=pose('a'); b=pose('b')
    if kind=='bed_foot':a['wall_anchor']='S'
    measured=Mock(side_effect=lambda p:ab if p['entity_id']=='a' else bb)
    assert relation_failure(dict(kind=kind),a,b,{},measured,front) is failed
    assert measured.call_args_list[0].args==(a,)
    if kind!='under_center':
        assert measured.call_args_list[1].args==(b,)
        assert measured.call_count==2
    else:assert measured.call_count==1
