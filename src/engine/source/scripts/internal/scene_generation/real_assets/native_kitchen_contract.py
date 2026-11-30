"""Consume source-bound native kitchen pair certificates without editing geometry."""
import json
import math
from pathlib import Path
from functools import lru_cache
from stage_checkpoint import HashMemo

_hashes=HashMemo()


@lru_cache(maxsize=128)
def _json(path,digest):
    return json.loads(Path(path).read_text())


def certificate(candidate):
    reference=candidate.get('native_kitchen_pair')
    if not reference:return None
    path=Path(reference['certificate_path'])
    if _hashes.digest(path)!=reference['certificate_sha256']:raise ValueError('Native kitchen pair certificate changed')
    value=_json(str(path),reference['certificate_sha256']);role=reference['role']
    if value.get('schema')!='rhg.native_kitchen_pair_qualification.v1' or not value.get('passed'):
        raise ValueError('Native kitchen installation is unqualified')
    if role not in ('parent','child'):raise ValueError('Invalid native kitchen component role')
    if (value[role+'_asset_id']!=candidate['asset_id'] or value[role+'_runtime_sha256']!=candidate['runtime_sha256']
            or value[role+'_canonical_transform']!=candidate['canonical_transform']):
        raise ValueError('Native kitchen component identity or frame differs from its qualification')
    if _hashes.digest(candidate['runtime_path'])!=candidate['runtime_sha256']:
        raise ValueError('Native kitchen component file changed')
    if _hashes.digest(value['source_manifest_path'])!=value['source_manifest_sha256']:
        raise ValueError('Native kitchen measured input manifest changed')
    if _hashes.digest(value['recipe_path'])!=value['source_recipe_sha256']:
        raise ValueError('Native kitchen source recipe changed')
    recipe=_json(value['recipe_path'],value['source_recipe_sha256'])
    for part in recipe['counter']['parts']+recipe['sink']['parts']:
        if _hashes.digest(part['canonical_path'])!=part['source_sha256'] or _hashes.digest(part['runtime_path'])!=part['runtime_sha256']:
            raise ValueError('Native kitchen original source or texture derivative changed')
    return value


def native_child_pose(parent,candidate):
    pair=certificate(parent)
    if not pair:return None
    child_pair=certificate(candidate)
    if not child_pair or pair!=child_pair or candidate['asset_id']!=pair['child_asset_id']:
        return None
    angle=math.radians(parent['yaw_deg']);x,y=pair['relative_child_center_xy_m']
    return {'center_xy_m':[parent['center_xy_m'][0]+math.cos(angle)*x-math.sin(angle)*y,
                           parent['center_xy_m'][1]+math.sin(angle)*x+math.cos(angle)*y],
            'base_z_m':parent.get('base_z_m',0)+pair['relative_child_base_z_m'],
            'yaw_deg':parent['yaw_deg']+pair['relative_yaw_deg']}


def verify_installed(bpy,item,child,parent,composition):
    import asset_import as adapter
    lookup={e['entity_id']:e for e in composition['entities']}
    parent_item=lookup[item.get('supported_by_entity_id') or item['support_entity_id']]
    pair=certificate(parent_item)
    if not pair or certificate(item)!=pair:raise ValueError('Scene native kitchen components do not share the qualified recipe')
    measured_parent=dict(parent_item,center_xy_m=parent['center_xy_m'],yaw_deg=parent['applied_yaw_deg'],base_z_m=parent['world_bbox_m'][0][2])
    expected=native_child_pose(measured_parent,item)
    center_error=math.dist(expected['center_xy_m'],child['center_xy_m'])
    base_error=abs(expected['base_z_m']-child['world_bbox_m'][0][2])
    yaw_error=abs((child['applied_yaw_deg']-expected['yaw_deg']+180)%360-180)
    if center_error>.003 or base_error>.003 or yaw_error>1e-4:
        raise ValueError('Scene native kitchen pair drifted from its authored component transform')
    pm=[bpy.data.objects[n] for n in parent['mesh_object_names']];cm=[bpy.data.objects[n] for n in child['mesh_object_names']]
    top=max(p['height_m'] for p in adapter.upward_planes(pm) if p['area_m2']>.02)
    low,high=adapter.mesh_bounds(cm);rim=adapter.choose_rim_plane(adapter.upward_planes(cm),low,high)
    gap=abs(top-rim['height_m']);openings=adapter.worktop_openings(pm,top)
    if not openings or gap>.005:raise ValueError('Native authored sink rim/opening is invalid after scene import')
    result={'certificate_sha256':item['native_kitchen_pair']['certificate_sha256'],
        'center_error_m':center_error,'base_error_m':base_error,'yaw_error_deg':yaw_error,
        'rim_contact_gap_m':gap,'authored_openings':openings,'passed':True,
        'geometry_cut':False,'geometry_rescaled':False,'pose_modified':False}
    child.update(mount_type='native_authored_kitchen_assembly',rim_support_contact_error_m=gap,
                 support_contact_error_m=gap,native_kitchen_installation=result)
    item.update(mount_type='native_authored_kitchen_assembly',native_kitchen_installation=result)
    return result
