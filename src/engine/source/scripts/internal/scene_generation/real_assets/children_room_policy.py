"""One secondary bedroom by default; purpose and appearance are soft intent only.

Physical bedroom types, authored purposes, source pins and hard fit gates survive.
No child age, gender, safety certification or asset eligibility is inferred.
"""
from __future__ import annotations
import copy

SCHEMA='rhg.children-room-policy.v1'
CHILD_ALIASES={'children','child','children_room','child_room','kids_room','kids_bedroom','children_bedroom','儿童房','儿童卧室'}
BEDROOM_TYPES={'bedroom','master_bedroom','primary_bedroom','guest_bedroom','secondary_bedroom'}
PURPOSE_KEYS=('room_purpose','purpose','intended_use')
PALETTE={'style_tags':['scandinavian','contemporary'],
         'colors':['green','yellow','blue','cream','light_brown'],
         'materials':['wood_look','fabric_look','textile_look'],
         'shapes':['soft_edges','round','simple','subtle_pattern']}


def _token(value):
    return str(value or '').strip().casefold().replace(' ','_').replace('-','_')


def is_children_room(room):
    for key in PURPOSE_KEYS:
        if room.get(key):return _token(room[key]) in CHILD_ALIASES
    return any(_token(room.get(key)) in CHILD_ALIASES for key in ('room_type','name','label'))


def apply_children_room_policy(document):
    result=copy.deepcopy(document)
    rooms=result.get('rooms',[])
    children=[r for r in rooms if is_children_room(r)]
    for room in children:
        room.setdefault('room_purpose','children')
        if _token(room.get('room_type')) in CHILD_ALIASES:room['room_type']='bedroom'
    if children:return result
    bedrooms=[r for r in rooms if _token(r.get('room_type')) in BEDROOM_TYPES]
    if len(bedrooms)<2:return result
    masters=[r for r in bedrooms if _token(r.get('room_type')) in {'master_bedroom','primary_bedroom'}
             or _token(r.get('room_id')) in {'master','primary','primary_bedroom','bedroom_1'}]
    if not masters:
        def area(room):
            b=room.get('bounds_m')
            d=room.get('dimensions_m')
            return (b[2]-b[0])*(b[3]-b[1]) if b else d[0]*d[1] if d else 0
        masters=[min(bedrooms,key=lambda r:(-area(r),str(r['room_id'])))]
    candidates=[r for r in bedrooms if r not in masters
                and not any(r.get(k) for k in PURPOSE_KEYS)
                and not r.get('purpose_explicit')]
    if candidates:
        room=min(candidates,key=lambda r:{'guest':'bedroom_2','master':'bedroom_1'}.get(str(r['room_id']),str(r['room_id'])))
        room['room_purpose']='children'
        room['room_purpose_source']=SCHEMA
    return result


def apply_children_style_need(need,entity,room,request):
    """Prefer lively existing styles without restricting the candidate universe."""
    if not is_children_room(room):return need
    if request.get('style') and request.get('style_policy','hard')=='hard':return need
    if (entity.get('style') or entity.get('style_tags') or
            (entity.get('requirements',{}).get('appearance') or {}).get('style_tags') or
            (entity.get('appearance') or {}).get('style_tags') or
            (need.get('explicit_appearance') or {}).get('style_tags')):
        return need
    result=copy.deepcopy(need)
    result.update(style_policy='soft',preferred_style_ids=list(PALETTE['style_tags']),
                  children_room_style_preference=SCHEMA)
    result.pop('domain_style_ids',None)
    # Local palette may coexist with explicit non-style dimensions.
    explicit=result.get('explicit_appearance') or {}
    preferences=result.setdefault('style_preferences',{})
    for key,value in PALETTE.items():
        if key not in explicit and key not in result.get('appearance_preference_locks',[]):preferences[key]=list(value)
    return result


def material_room_plan(floor_plan,room_purposes):
    """Attach appearance purpose to a detached plan; frozen shell geometry stays exact."""
    result=copy.deepcopy(floor_plan)
    keys=(*PURPOSE_KEYS,'room_purpose_source','purpose_explicit','wall_material_id')
    for room in result.get('rooms',[]):
        intent=room_purposes.get(room['room_id'],{})
        room.update({key:copy.deepcopy(intent[key]) for key in keys if key in intent})
    return apply_children_room_policy(result)
