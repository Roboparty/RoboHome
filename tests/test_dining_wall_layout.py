import copy
import pytest
from dining_wall_layout import plan_group,point_after


def furniture():
    def row(eid,cat,cx,cy,w,h,front,yaw):
        return dict(entity_id=eid,category=cat,room_id='dining',world_bbox_m=[[cx-w/2,cy-h/2,0],[cx+w/2,cy+h/2,.8]],
                    center_xy_m=[cx,cy],yaw_deg=yaw,world_front_vector_xy=front)
    return [row('table','dining_table',10.5,4.85,1.,1.8,[-1,0],90),
            row('a','dining_chair',9.7,4.8,.5,.45,[1,0],90),row('b','dining_chair',9.7,5.3,.5,.45,[1,0],90),
            row('c','dining_chair',11.3,4.8,.5,.45,[-1,0],270),row('d','dining_chair',11.3,5.3,.5,.45,[-1,0],270)]


def test_rotates_table_ccw_and_centers_two_seats_per_long_side():
    rows=furniture();before=copy.deepcopy(rows)
    p=plan_group(rows,west_wall_x=8.03,table_center_y=6.)
    assert rows==before
    table=p['poses']['table'];assert table['yaw_deg']==180
    assert table['bounds_xy_m']==pytest.approx([8.05,5.5,9.85,6.5])
    north=[q for k,q in p['poses'].items() if k!='table' and q['front'][1]<0]
    south=[q for k,q in p['poses'].items() if k!='table' and q['front'][1]>0]
    assert len(north)==len(south)==2
    assert sorted(q['center_xy_m'][0] for q in north)==pytest.approx([8.5,9.4])
    assert sorted(q['center_xy_m'][0] for q in south)==pytest.approx([8.5,9.4])
    assert all(q['bounds_xy_m'][1]==pytest.approx(6.58) for q in north)
    assert all(q['bounds_xy_m'][3]==pytest.approx(5.42) for q in south)
    assert point_after([11.5,4.85],table)==pytest.approx([8.95,7.])


def test_does_not_silently_drop_or_invent_chairs():
    with pytest.raises(ValueError):plan_group(furniture()[:-1],west_wall_x=8.03,table_center_y=6.)
