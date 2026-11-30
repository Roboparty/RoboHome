import copy
import pytest
from revise_connections_layout import revise_plan


def sample():
    def edge(a,b,ori,line,span,**extra):
        return dict(room_ids=[a,b],room_types=[a,b],wall_orientation=ori,wall_line_m=line,
                    overlap_interval_m=span,overlap_len_m=span[1]-span[0],**extra)
    door=dict(door_id='door__dining__bath',room_ids=['dining','bath'],room_types=['dining_room','bathroom'],
              wall_orientation='V',wall_line_m=7.93,door_interval_m=[4.555,5.555],door_width_m=1.,door_height_m=2.4)
    return dict(wall_thickness_m=.2,wall_height_m=3.,rooms=[{'room_id':r} for r in ('dining','living','bath','hallway')],
                windows=[{'window_id':'untouched'}],doors=[door,{'door_id':'entry','room_ids':['dining','outside']}],
                topology_adjacencies=[edge('dining','living','H',6.45,[7.93,12.99],open_connection=True,open_interval_m=[9.96,10.96],opening_height_m=2.4),
                                      edge('dining','bath','V',7.93,[3.66,6.45],door_id=door['door_id'],door_interval_m=door['door_interval_m']),
                                      edge('hallway','bath','H',7.06,[5.93,7.93])])


def test_open_public_space_and_move_bath_entrance_without_mutating_source():
    before=sample(); frozen=copy.deepcopy(before)
    p,change=revise_plan(before)
    assert before==frozen
    public=p['topology_adjacencies'][0]
    assert public['partition_removed'] and public['open_interval_m']==[7.93,12.99]
    assert public['opening_height_m']==3. and public['clear_width_m']==pytest.approx(4.86)
    assert 'door_id' not in p['topology_adjacencies'][1]
    assert p['topology_adjacencies'][2]['door_id']=='door__hallway__bath'
    new=p['doors'][0]
    assert new['room_ids']==['hallway','bath'] and new['wall_orientation']=='H'
    assert new['wall_line_m']==7.06 and new['door_interval_m']==pytest.approx([6.43,7.43])
    assert p['doors'][1:]==before['doors'][1:]
    assert p['rooms']==before['rooms'] and p['windows']==before['windows']
    assert change['rotation_deg']==90.


@pytest.mark.parametrize('problem',['missing','duplicate','too_small','already_open'])
def test_reject_incompatible_source_before_mutation(problem):
    p=sample()
    if problem=='missing': p['topology_adjacencies'].pop()
    elif problem=='duplicate':p['topology_adjacencies'].append(copy.deepcopy(p['topology_adjacencies'][2]))
    elif problem=='too_small':p['topology_adjacencies'][2]['overlap_interval_m']=[5.93,6.95]
    else:p['topology_adjacencies'][2]['open_connection']=True
    frozen=copy.deepcopy(p)
    with pytest.raises(ValueError):revise_plan(p)
    assert p==frozen
