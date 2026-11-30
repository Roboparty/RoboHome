"""Resolve authored rugs and native furniture support before metric freezing."""
import copy
import math

_BODY_PROJECTIONS={}
_BOTTOM_VERTS_CACHE={}


def _bottom_vertices_entry(raw, np):
    cached=_BOTTOM_VERTS_CACHE.get(id(raw))
    if cached is not None and cached[0] is raw:
        return cached[1],cached[2],cached[3],cached[4]
    points=np.asarray(raw,dtype=float)
    if len(points):
        min_x=float(points[:,0].min());max_x=float(points[:,0].max())
        min_y=float(points[:,1].min());max_y=float(points[:,1].max())
        aabb=(min_x,min_y,max_x,max_y)
        contact_mask=points[:,2]<=.005
    else:
        aabb=None
        contact_mask=points[:,2]<=.005 if points.ndim==2 and points.shape[1]>=3 else np.zeros(0,dtype=bool)
    if len(_BOTTOM_VERTS_CACHE)>=4096:_BOTTOM_VERTS_CACHE.clear()
    _BOTTOM_VERTS_CACHE[id(raw)]=(raw,points,aabb,contact_mask,points[:,2] if len(points) else None)
    return points,aabb,contact_mask,(points[:,2] if len(points) else None)


def body_projection(row):
    """Keep lower folds when the highest support patch covers only part of a rug."""
    import json
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from shapely.prepared import prep
    key=(row['evidence_sha256'],json.dumps(row['identity'],sort_keys=True))
    if key not in _BODY_PROJECTIONS:
        faces=[];height=0.
        for triangle in row['triangles_xyz_m']:
            top=max(p[2] for p in triangle);height=max(height,top)
            if top<=.005001:continue
            face=Polygon([(p[0],p[1]) for p in triangle])
            if face.is_valid and face.area>1e-12:faces.append(face)
        union=unary_union(faces)
        _BODY_PROJECTIONS[key]=(prep(union),height,union.bounds if not union.is_empty else None)
    return _BODY_PROJECTIONS[key]


def resolve(assigned,room_id,plan):
    from support_regions import regions,errors
    from source_support import transform_polygon,support_mode
    from shapely.geometry import Point
    import shapely
    import numpy as np
    poses={k:dict(e,selected_support_surface=copy.deepcopy(e.get('selected_support_surface')))
           for k,e in assigned.items() if e['room_id']==room_id}
    rugs=[p for p in poses.values() if p['role'] in ('rug','carpet')]
    deltas={}
    for rug in rugs:
        row=rug.get('_surface_feedback')
        if not row:return None,{'reason':'floor_cover_surface_unknown','entity_id':rug['entity_id']}
        patches=regions(row)
        if not patches:return None,{'reason':'floor_cover_has_no_measured_plane','entity_id':rug['entity_id']}
        patch=patches[0];height=patch['height_m']
        body,body_height,body_bounds=body_projection(row)
        patch_bounds=patch['geometry'].bounds
        if body_bounds is not None:
            rug_min_x=min(patch_bounds[0],body_bounds[0]);rug_min_y=min(patch_bounds[1],body_bounds[1])
            rug_max_x=max(patch_bounds[2],body_bounds[2]);rug_max_y=max(patch_bounds[3],body_bounds[3])
        else:
            rug_min_x,rug_min_y,rug_max_x,rug_max_y=patch_bounds
        yaw=math.radians(-rug['yaw_deg']);c,s=math.cos(yaw),math.sin(yaw);cx,cy=rug['center_xy_m']
        for eid,e in poses.items():
            if e['role'] in ('rug','carpet') or support_mode(e) or e.get('base_z_m',0)>.005:continue
            geometry=e.get('source_support_geometry') or {}
            raw=geometry.get('bottom_vertices_xyz_m')
            if raw is None:return None,{'reason':'floor_contact_geometry_unknown','entity_id':eid}
            # Actual bottom-band vertices, not the filled hull between separate feet.
            points,aabb,contact_mask,z_col=_bottom_vertices_entry(raw,np)
            if aabb is None:continue
            angle=math.radians(e['yaw_deg']);co,si=math.cos(angle),math.sin(angle)
            ex,ey=e['center_xy_m']
            # Fast AABB reject in rug-local coordinates before constructing Shapely points.
            rc00=c*co-s*si;rc01=-c*si-s*co;rc10=s*co+c*si;rc11=-s*si+c*co
            tdx=ex-cx;tdy=ey-cy
            tx=c*tdx-s*tdy;ty=s*tdx+c*tdy
            lx0,ly0,lx1,ly1=aabb
            cx_min=tx+min(rc00*lx0,rc00*lx1)+min(rc01*ly0,rc01*ly1)
            cx_max=tx+max(rc00*lx0,rc00*lx1)+max(rc01*ly0,rc01*ly1)
            if cx_max<rug_min_x-1e-6 or cx_min>rug_max_x+1e-6:continue
            cy_min=ty+min(rc10*lx0,rc10*lx1)+min(rc11*ly0,rc11*ly1)
            cy_max=ty+max(rc10*lx0,rc10*lx1)+max(rc11*ly0,rc11*ly1)
            if cy_max<rug_min_y-1e-6 or cy_min>rug_max_y+1e-6:continue
            x=ex+co*points[:,0]-si*points[:,1]-cx
            y=ey+si*points[:,0]+co*points[:,1]-cy
            local_points=shapely.points(c*x-s*y,s*x+c*y)
            contact=patch['prepared'].covers(local_points[contact_mask])
            if not any(contact):
                if any(body.covers(local_points[z_col<body_height-.005])):
                    return None,{'reason':'floor_cover_intersects_low_body','entity_id':eid,'rug':rug['entity_id']}
                continue
            # Keep layout consistent with saved-geometry validation, which
            # certifies a furniture/cover overlap only for covers whose whole
            # saved surface stays within the 5 mm band. A cover with raised
            # features well above its measured plane cannot carry feet at all.
            if body_height>height+.005001:
                return None,{'reason':'floor_cover_raised_features_under_feet','entity_id':eid,
                             'rug':rug['entity_id'],'measured_plane_m':height,'cover_max_height_m':body_height}
            if height<=.005001 and body_height<=.005001:
                e.setdefault('floor_cover_contact_evidence',[]).append({
                    'floor_cover_entity_id':rug['entity_id'],'floor_cover_asset_id':rug['asset_id'],
                    'measured_cover_plane_z_m':height,'furniture_bottom_z_m':e['base_z_m'],
                    'floor_remains_primary_support':True,'contact_tolerance_m':.005,
                    'source_evidence_path':row['evidence_path'],'source_evidence_sha256':row['evidence_sha256'],
                    'required_gate':'actual_all_triangle_intersections_within_5mm_of_common_floor_contact_plane',
                    'physical_compression_model':'unknown_not_assumed'})
                continue
            if not all(contact):return None,{'reason':'floor_cover_partially_under_feet','entity_id':eid,'rug':rug['entity_id']}
            delta=rug.get('base_z_m',0)+height-e['base_z_m']
            e['base_z_m']+=delta
            failure=errors(rug,e)
            if failure:return None,{'reason':'floor_cover_support_coverage','entity_id':eid,'detail':failure}
            e['support_entity_id']=rug['entity_id']
            e['derived_support_relation']={'source':'actual_floor_cover_mesh_and_furniture_bottom_contacts',
                'authored_support_parent_entity_id':None,'added_support_parent_entity_id':rug['entity_id'],
                'original_floor_height_m':e['base_z_m']-delta,'vertical_translation_m':delta,
                'original_task_relations_retained':True,'stage':'joint_search_before_freeze'}
            deltas[eid]=delta
    # Preserve all original parent relations and propagate their rigid height change.
    unresolved=set(poses)-set(deltas)
    for _ in range(len(poses)):
        changed=False
        for eid in list(unresolved):
            e=poses[eid];parent=e.get('supported_by_entity_id') or e.get('support_entity_id')
            if parent not in deltas:continue
            delta=deltas[parent];e['base_z_m']+=delta
            if e.get('selected_support_surface'):e['selected_support_surface']['surface_z_world_m']+=delta
            e['floor_cover_ancestor_height_delta_m']=delta;deltas[eid]=delta;unresolved.remove(eid);changed=True
        if not changed:break
    if any(e['base_z_m']+e['dimensions_m'][2]>plan['wall_height_m']+.001 for e in poses.values()):
        return None,{'reason':'floor_cover_elevation_exceeds_room'}
    from floor_body_geometry import collision
    for rug in rugs:
        for e in poses.values():
            if e['role'] in ('rug','carpet') or (support_mode(e) and not e.get('derived_support_relation')):continue
            error=collision(rug,e,required=plan.get('_floor_body_required',False))
            if error:return None,error
    return poses,None
