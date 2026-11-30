"""Explicit topology revision for the reviewed 120 m² house; no input mutation."""
import copy


def revise_plan(source):
    plan=copy.deepcopy(source)
    def edge(a,b):
        found=[q for q in plan['topology_adjacencies'] if set(q['room_ids'])=={a,b}]
        if len(found)!=1:raise ValueError(f'Expected one shared wall: {a}/{b}')
        return found[0]
    public=edge('dining','living');old=edge('dining','bath');new=edge('hallway','bath')
    doors=[d for d in plan['doors'] if set(d['room_ids'])=={'dining','bath'}]
    if len(doors)!=1:raise ValueError('Expected one existing dining/bathroom door')
    door=doors[0];original=copy.deepcopy(door)
    if old['wall_orientation']!='V' or new['wall_orientation']!='H' or public['wall_orientation']!='H':
        raise ValueError('This saved-scene preset expects the reviewed east entrance and north hallway')
    if new.get('door_id') or new.get('open_connection'):raise ValueError('Hallway wall already has an opening')
    lo,hi=new['overlap_interval_m'];width=door['door_width_m'];thick=plan['wall_thickness_m']
    if hi-lo < width+2*thick:raise ValueError('Insufficient wall for door and jambs')
    interval=[(lo+hi-width)/2,(lo+hi+width)/2]
    opening_keys=('door_id','door_interval_m','door_width_m','door_height_m','opening_height_m','head_height_m',
                  'sill_height_m','open_interval_m','clear_width_m','connection_kind')
    for key in opening_keys:old.pop(key,None)
    old['open_connection']=False
    door.update(door_id='door__hallway__bath',room_ids=['hallway','bath'],room_types=['hallway','bathroom'],
                wall_orientation='H',wall_line_m=new['wall_line_m'],door_interval_m=interval,
                source='explicit_saved_scene_connection_revision',swing_room_id='bath')
    door.update(opening_height_m=door['door_height_m'],head_height_m=door['door_height_m'],sill_height_m=0.)
    for key in opening_keys:
        if key in door:new[key]=copy.deepcopy(door[key])
    new['open_connection']=False
    public.update(open_connection=True,partition_removed=True,open_interval_m=list(public['overlap_interval_m']),
                  clear_width_m=round(public['overlap_interval_m'][1]-public['overlap_interval_m'][0]-thick,6),
                  opening_height_m=plan['wall_height_m'],head_height_m=plan['wall_height_m'],sill_height_m=0.,
                  connection_kind='full_height_public_space_no_partition')
    change=dict(old_door=original,new_door=copy.deepcopy(door),rotation_deg=90.,
                old_center_xy_m=[original['wall_line_m'],sum(original['door_interval_m'])/2],
                new_center_xy_m=[sum(interval)/2,new['wall_line_m']],public_connection=copy.deepcopy(public))
    return plan,change
