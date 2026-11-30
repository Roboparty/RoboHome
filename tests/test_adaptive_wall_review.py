"""Independent geometry review for the r13 soft preference correction."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str((Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'))
import adaptive_relations as adaptive


def bounds(p):
    x,y=p['center_xy_m'];w,d=p['size']
    return [x-w/2,y-d/2,x+w/2,y+d/2]


def fixture():
    # Exact relevant r13 saved room/opening coordinates.
    return dict(wall_thickness_m=.2,
        rooms=[dict(room_id='living',bounds_m=[7.93,6.45,12.99,11.85])],
        windows=[dict(room_id='living',wall_orientation='V',wall_line_m=12.99,window_interval_m=[7.55,10.75])],
        doors=[dict(room_ids=['hallway','living'],wall_orientation='V',wall_line_m=7.93,door_interval_m=[7.39,8.39])],
        topology_adjacencies=[
            dict(room_ids=['dining','living'],wall_orientation='H',wall_line_m=6.45,open_connection=True,open_interval_m=[9.96,10.96]),
            dict(room_ids=['living','balcony'],wall_orientation='H',wall_line_m=11.85,open_connection=True,open_interval_m=[8.64,12.54]),
            dict(room_ids=['living','bedroom_3'],wall_orientation='V',wall_line_m=7.93,open_connection=False,overlap_interval_m=[8.72,11.85])])


def transform(plan, point):
    out=copy.deepcopy(plan)
    for room in out['rooms']:
        b=room['bounds_m'];a,c=point(b[:2]),point(b[2:])
        room['bounds_m']=[min(a[0],c[0]),min(a[1],c[1]),max(a[0],c[0]),max(a[1],c[1])]
    for key in ('windows','doors','topology_adjacencies'):
        for row in out[key]:
            field=next(k for k in ('window_interval_m','door_interval_m','open_interval_m','overlap_interval_m') if k in row)
            lo,hi=row[field];line=row['wall_line_m']
            a,c=[point(v) for v in ([(line,lo),(line,hi)] if row['wall_orientation']=='V' else [(lo,line),(hi,line)])]
            vertical=abs(a[0]-c[0])<1e-8
            row.update(wall_orientation='V' if vertical else 'H',wall_line_m=a[0] if vertical else a[1])
            row[field]=sorted([a[1] if vertical else a[0],c[1] if vertical else c[0]])
    return out


@pytest.mark.parametrize('matrix',[(1,0,0,1),(-1,0,0,1),(0,-1,1,0)])
def test_r13_west_media_wall_wins_under_translation_reflection_rotation(matrix):
    a,b,c,d=matrix
    def vector(v):return [a*v[0]+b*v[1],c*v[0]+d*v[1]]
    def point(v):
        x,y=vector(v);return [x+17,y-23]
    plan=transform(fixture(),point)
    rb=plan['rooms'][0]['bounds_m'];inner=[rb[0]+.105,rb[1]+.105,rb[2]-.105,rb[3]-.105]
    scores=[]
    for front in [(-1,0),(1,0),(0,-1),(0,1)]:
        sofa=dict(role='sofa',room_id='living',center_xy_m=point([10.46,9.15]),size=[1,1],front=vector(front))
        scores.append(adaptive.penalty(sofa,{},inner,bounds,lambda p:p['front'],plan))
    assert scores[0] < min(scores[1:])
    assert scores==pytest.approx([1.7678227360,4.0414258189,3.0154639175,4.3762886598],abs=1e-9)


def test_nonboundary_and_other_room_openings_do_not_cut_the_wall():
    plan=fixture();inner=[8.035,6.555,12.885,11.745]
    baseline=adaptive.wall_openings(plan,'living',inner,'W')
    plan['windows'] += [dict(room_id='living',wall_orientation='V',wall_line_m=9.5,window_interval_m=[6.45,11.85]),
                        dict(room_id='other',wall_orientation='V',wall_line_m=7.93,window_interval_m=[6.45,11.85])]
    assert adaptive.wall_openings(plan,'living',inner,'W')==baseline==[(7.39,8.39)]
    assert adaptive.wall_openings(plan,'living',inner,'N')==[(8.64,12.54)]
    assert adaptive.wall_openings(plan,'living',inner,'S')==[(9.96,10.96)]


def test_valid_gapped_native_shared_opening_remains_a_wall_break():
    plan=dict(wall_thickness_m=.2,rooms=[dict(room_id='r',bounds_m=[0,0,5,5]),
        dict(room_id='q',bounds_m=[5.2,0,9,5])],windows=[],doors=[],topology_adjacencies=[
        dict(room_ids=['r','q'],wall_orientation='V',wall_line_m=5.1,edge_gap_m=.2,
             overlap_interval_m=[0,5],open_connection=True,open_interval_m=[2,3])])
    assert adaptive.wall_openings(plan,'r',[.105,.105,4.895,4.895],'E')==[(2,3)]
