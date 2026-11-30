"""Supplement wide coverage with an explicitly labelled closer indoor view."""
import copy


def add_living_detail_views(rows):
    output=list(rows)
    if any(camera.get('camera_id')=='living_seating_detail' for _,camera in rows):return output
    source=next((camera for _,camera in rows if camera.get('camera_id')=='room_living_alternative'),None)
    if source is None:return output
    detail=copy.deepcopy(source)
    # Same source scene, eye height and light/material configuration. This is
    # an additional view, never a substitute for whole-room coverage evidence.
    detail.update(camera_id='living_seating_detail',required=False,
                  location=[2.1,1.8,1.55],target=[4.2,4.15,.7],lens_mm=35.,shift_y=0.,
                  focus_entity_ids=['sofa','coffee_table','cup'])
    output.append((max((i for i,_ in rows),default=-1)+1,detail))
    return output
