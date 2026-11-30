"""Explicit, source-bound omission of un-installable internal generated leaves."""
import hashlib
import json
import os
import math
import re

SCHEMA='rhg.door-leaf-fallback.v1'
SCENE_KEY='rhg_door_leaf_fallback_json'
POLICIES={'strict','open_internal_v1'}
PREFIXES=('door_leaf__','door_leaf_detail__','door_handle__','door_hinge_pin__',
          'door_hinge_plate__','door_hinge_continuous_bridge__','door_leaf_hinge_strap__',
          'door_frame__','door_swing_keepout__')

def signature(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def policy(value=None):
    value=os.environ.get('RHG_DOOR_LEAF_FALLBACK_POLICY','strict') if value is None else value
    if value not in POLICIES:raise ValueError('Unknown door leaf fallback policy')
    return value

def omission_allowed(plan,door):
    ids=door.get('room_ids',[])
    known={r['room_id']:r for r in plan.get('rooms',[])}
    if len(ids)!=2 or len(set(ids))!=2 or not set(ids)<=known.keys():return False
    room_types={known[r].get('room_type') for r in ids}|set(door.get('room_types',[]))
    if None in room_types or door.get('exterior') or room_types & {'exterior','balcony','terrace','outdoor','courtyard'}:return False
    if door.get('allow_leaf_omission') is False:return False
    if any(door.get(k) for k in ('leaf_required','door_leaf_required','privacy_required','security_required','fire_rated')):
        return False
    return True

def proven_failure(evidence):
    rows=evidence.get('candidates',[])
    if not isinstance(rows,list) or len(rows)!=4:return False
    axes=[]
    for row in rows:
        axis=row.get('opened_axis')
        if (not isinstance(axis,list) or len(axis)!=3 or any(type(v) not in (int,float) or not math.isfinite(v) for v in axis)
                or axis[2]!=0 or sorted(abs(v) for v in axis[:2])!=[0,1]):return False
        axes.append(tuple(axis))
    directions=set(axes)
    return (len(directions)==2 and tuple(-v for v in axes[0]) in directions
        and evidence.get('selected_index') is None
        and all(r.get('passed') is False and (r.get('first_collision') or {}).get('status')=='collision' for r in rows)
        and {(r.get('hinge_side'),axis) for r,axis in zip(rows,axes)}
            =={(side,axis) for side in ('low','high') for axis in directions})

def is_component(obj,did):
    return (obj.name=='door_hinge_joint__'+did or
            (obj.get('portal_id')==did and obj.name.startswith(PREFIXES)))

def preserved_snapshot(bpy,excluded):
    rows=[]
    for obj in bpy.context.scene.objects:
        if obj.name in excluded:continue
        row=dict(name=obj.name,type=obj.type,matrix=[list(v) for v in obj.matrix_world])
        if obj.type=='MESH':
            row.update(vertices=[list(obj.matrix_world@v.co) for v in obj.data.vertices],
                       faces=[list(p.vertices) for p in obj.data.polygons],
                       materials=[m.name if m else None for m in obj.data.materials])
        rows.append(row)
    return signature(sorted(rows,key=lambda r:r['name']))

def omit_failed_leaf(bpy,plan,door,evidence):
    from doorway_projection import measure_connection
    if not omission_allowed(plan,door) or not proven_failure(evidence):
        raise ValueError('Door fallback requires eligible internal connection and four proven collisions')
    did=door['door_id'];objects=[o for o in bpy.context.scene.objects if is_component(o,did)]
    names={o.name for o in objects}
    if 'door_leaf__'+did not in names or 'door_hinge_joint__'+did not in names:
        raise ValueError('Incomplete generated door cannot be silently omitted')
    if any(child.name not in names for obj in objects for child in obj.children):
        raise ValueError('Door fallback would detach an unrelated child')
    before=preserved_snapshot(bpy,names)
    for obj in objects:bpy.data.objects.remove(obj,do_unlink=True)
    bpy.context.view_layer.update()
    after=preserved_snapshot(bpy,set())
    if before!=after:raise ValueError('Door omission modified unrelated scene geometry')
    opening=measure_connection(bpy,plan,door)
    if not opening['passed'] or not any(r.get('has_wall_jambs') for r in opening['depth_slices']):
        raise ValueError('Omitted leaf must retain a measured, bounded wall opening')
    return dict(door_id=did,reason='four_generated_hinge_orientations_collide',
        disposition='open_internal_connection_without_leaf',room_ids=door['room_ids'],
        removed_objects=sorted(names),installation_failure=evidence,
        opening_readback=opening,original_door_record_sha256=signature(door),
        preserved_non_door_sha256_before=before,preserved_non_door_sha256_after=after,
        lost_capabilities=['door_closure','door_privacy','door_actuation'],
        topology_and_opening_dimensions_unchanged=True)

def decision_identity(receipt):
    return dict(policy=receipt['policy'],floor_plan_sha256=receipt['floor_plan_sha256'],
        original_door_count=receipt['original_door_count'],retained_door_ids=receipt['retained_door_ids'],
        omitted_doors=[{k:row[k] for k in ('door_id','reason','disposition','room_ids',
                      'original_door_record_sha256','lost_capabilities')} for row in receipt['omitted_doors']])

def make_receipt(plan,omitted,selected_policy):
    omitted_ids={r['door_id'] for r in omitted}
    return dict(schema=SCHEMA,policy=policy(selected_policy),floor_plan_sha256=signature(plan),
        original_door_count=len(plan.get('doors',[])),
        retained_door_ids=[d['door_id'] for d in plan.get('doors',[]) if d['door_id'] not in omitted_ids],
        omitted_doors=omitted,degraded=bool(omitted),
        acceptance_scope='open connections retained; omitted leaves are not installed or actuated doors')

def retained_doors(plan,receipt=None):
    doors=plan.get('doors',[])
    if receipt is None:return doors
    if (receipt.get('schema')!=SCHEMA or receipt.get('policy')!='open_internal_v1'
        or receipt.get('floor_plan_sha256')!=signature(plan)
        or receipt.get('original_door_count')!=len(doors)):
        raise ValueError('Door fallback receipt differs from declared floor plan/policy')
    byid={d['door_id']:d for d in doors};omitted=receipt.get('omitted_doors')
    if not isinstance(omitted,list):raise ValueError('Door fallback omissions must be a list')
    ids=[r['door_id'] for r in omitted]
    if len(set(ids))!=len(ids) or set(ids)-byid.keys():raise ValueError('Unknown or duplicate omitted door')
    for row in omitted:
        door=byid[row['door_id']]
        before=row.get('preserved_non_door_sha256_before');after=row.get('preserved_non_door_sha256_after')
        opening=row.get('opening_readback') or {}
        if (not omission_allowed(plan,door) or not proven_failure(row.get('installation_failure',{}))
            or row.get('original_door_record_sha256')!=signature(door)
            or row.get('topology_and_opening_dimensions_unchanged') is not True
            or not isinstance(before,str) or not re.fullmatch('[0-9a-f]{64}',before)
            or not isinstance(after,str) or not re.fullmatch('[0-9a-f]{64}',after) or before!=after
            or opening.get('passed') is not True or not any(r.get('has_wall_jambs') is True for r in opening.get('depth_slices',[]))
            or row.get('reason')!='four_generated_hinge_orientations_collide'
            or row.get('disposition')!='open_internal_connection_without_leaf'
            or row.get('room_ids')!=door.get('room_ids')
            or row.get('lost_capabilities')!=['door_closure','door_privacy','door_actuation']):
            raise ValueError('Invalid or unauthorized door fallback evidence')
    result=[d for d in doors if d['door_id'] not in set(ids)]
    if receipt.get('retained_door_ids')!=[d['door_id'] for d in result] or receipt.get('degraded')!=bool(omitted):
        raise ValueError('Door fallback denominator changed')
    return result

def scene_receipt(bpy):
    value=bpy.context.scene.get(SCENE_KEY)
    return json.loads(value) if value else None

def validate_saved(bpy,manifest):
    from doorway_projection import measure_connection
    from door_joint_pose import read_joint_pose
    plan=manifest['floor_plan'];receipt=manifest.get('door_leaf_fallback')
    embedded=scene_receipt(bpy)
    if embedded!=receipt:raise ValueError('Saved door fallback marker differs from manifest')
    retained=retained_doors(plan,receipt)
    if receipt is None:return dict(passed=True,degraded=False,omitted_doors=[])
    actual=[]
    for row in receipt['omitted_doors']:
        did=row['door_id'];door=next(d for d in plan['doors'] if d['door_id']==did)
        remaining=[o.name for o in bpy.context.scene.objects if is_component(o,did)]
        opening=measure_connection(bpy,plan,door)
        if remaining or not opening['passed'] or not any(r.get('has_wall_jambs') for r in opening['depth_slices']):
            raise ValueError('Saved omitted-door connection obstructed, unbounded or has residual hardware: '+did)
        actual.append(dict(door_id=did,passed=True,remaining_components=remaining,opening_readback=opening))
    for door in retained:read_joint_pose(bpy,door)
    return dict(passed=True,degraded=bool(actual),omitted_doors=actual,
        original_door_count=len(plan['doors']),retained_door_ids=[d['door_id'] for d in retained],
        receipt_sha256=signature(receipt),scope='saved meshes and original connected openings; no physics qualification')
