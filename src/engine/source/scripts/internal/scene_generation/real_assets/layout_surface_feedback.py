"""Measured mesh feedback for a subsequent layout attempt, never pose repair."""
import json
import math
from pathlib import Path
from stage_checkpoint import HashMemo,atomic_json


def identity(entity):
    return {k:entity.get(k) for k in ('asset_id','asset_sha256','runtime_sha256','canonical_transform')}


def capture(bpy,composition,measurements,path,upward_planes):
    from source_support import support_mode
    measured={m['entity_id']:m for m in measurements};entities={e['entity_id']:e for e in composition['entities']}
    parents={e.get('supported_by_entity_id') or e.get('support_entity_id') for e in entities.values() if support_mode(e)=='surface'}
    records={}
    for parent_id in sorted(parents-{None}):
        e=entities[parent_id];key=e['pool_candidate_key']
        if key in records:continue
        if e['uniform_scale']!=1.:raise ValueError('Surface feedback requires native source scale')
        meshes=[bpy.data.objects[n] for n in measured[parent_id]['mesh_object_names']]
        yaw=math.radians(-e['yaw_deg']);c,s=math.cos(yaw),math.sin(yaw);cx,cy=e['center_xy_m'];base=e['base_z_m']
        triangles=[]
        for obj in meshes:
            obj.data.calc_loop_triangles()
            for tri in obj.data.loop_triangles:
                world=[obj.matrix_world@obj.data.vertices[i].co for i in tri.vertices]
                normal=(world[1]-world[0]).cross(world[2]-world[0])
                if normal.length<1e-12 or normal.normalized().z<.95:continue
                triangles.append([[c*(v.x-cx)-s*(v.y-cy),s*(v.x-cx)+c*(v.y-cy),v.z-base] for v in world])
        planes=[dict(p,height_m=p['height_m']-base) for p in upward_planes(meshes)]
        records[key]={'identity':identity(e),'triangles_xyz_m':triangles,'upward_planes':planes,
            'source_entity_id':parent_id,'source_scene_id':composition['scene_id'],'source_scale':1.,
            'method':'actual_imported_upward_triangles_inverse_rigid_pose','pose_modified':False}
    atomic_json(path,{'schema':'rhg.layout_surface_feedback.v1','records':records,
        'purpose':'new_attempt_layout_input_only','shared_attribute_records_modified':False})


def load(request, parsed_cache=None):
    # Cache parsing only; every reference still passes through HashMemo.
    records={};memo=HashMemo()
    for item in request.get('support_surface_feedback',[]):
        path=Path(item['path'])
        if memo.digest(path)!=item['sha256']:raise ValueError('Support surface feedback hash changed')
        cache_key=(str(path),item['sha256'])
        if parsed_cache is None:
            data=json.loads(path.read_text())
        else:
            if cache_key not in parsed_cache:
                parsed_cache[cache_key]=json.loads(path.read_text())
            data=parsed_cache[cache_key]
        if data['schema']!='rhg.layout_surface_feedback.v1':raise ValueError('Invalid support surface feedback')
        for key,row in data['records'].items():
            if key in records and records[key]['identity']!=row['identity']:raise ValueError('Conflicting feedback identity')
            records.setdefault(key,dict(row,evidence_path=str(path),evidence_sha256=item['sha256']))
    return records


def attach(candidate,records):
    row=records.get(candidate.get('pool_candidate_key'))
    if row is None:
        # Prepared assets may carry a measured source support plane before a
        # saved-scene feedback pass exists. Promote that bounded rectangle to
        # the same feedback contract so support checks remain identical.
        evidence=candidate.get('source_support_plane_evidence') or {}
        bbox=evidence.get('bbox_m')
        height=evidence.get('height_m')
        if (isinstance(bbox,list) and len(bbox)==2
                and all(isinstance(point,list) and len(point)>=2 for point in bbox)
                and isinstance(height,(int,float)) and math.isfinite(float(height))
                and float(bbox[1][0])>float(bbox[0][0])
                and float(bbox[1][1])>float(bbox[0][1])):
            x0,y0=float(bbox[0][0]),float(bbox[0][1])
            x1,y1=float(bbox[1][0]),float(bbox[1][1])
            z=float(height)
            fallback=dict(identity=identity(candidate),
                evidence_sha256=evidence.get('evidence_sha256',candidate.get('asset_sha256')),
                evidence_path=evidence.get('evidence_path','prepared_source_support_plane'),
                triangles_xyz_m=[[[x0,y0,z],[x1,y0,z],[x1,y1,z]],
                                 [[x0,y0,z],[x1,y1,z],[x0,y1,z]]],
                upward_planes=[dict(height_m=z,area_m2=(x1-x0)*(y1-y0))],
                source_entity_id=None,source_scene_id=None,source_scale=1.,
                method='prepared_source_support_plane_evidence',pose_modified=False)
            result=dict(candidate,_surface_feedback=fallback,
                source_support_plane_offset_m=z)
            return result
        return candidate
    if row['identity']!=identity(candidate):raise ValueError('Support surface feedback source changed')
    result=dict(candidate,_surface_feedback=row)
    # Match the assembly gate: a small raised fold is not a rug-wide support
    # plane. Keep the existing 10% footprint-area requirement unchanged.
    minimum_area=max(.05,candidate['dimensions_m'][0]*candidate['dimensions_m'][1]*.10)
    planes=[p for p in row['upward_planes'] if p['area_m2']>=minimum_area]
    if planes and not candidate.get('native_kitchen_pair'):
        result['source_support_plane_offset_m']=max(p['height_m'] for p in planes)
        result['source_support_plane_evidence']={'height_m':result['source_support_plane_offset_m'],
            'evidence_path':row['evidence_path'],'evidence_sha256':row['evidence_sha256'],
            'status':'measured','method':'actual_imported_upward_surface_feedback'}
    return result


def errors(parent,child):
    row=parent.get('_surface_feedback');hull=child.get('_layout_contact_hull')
    if not row or not hull:return []
    yaw=math.radians(-parent['yaw_deg']);c,s=math.cos(yaw),math.sin(yaw);cx,cy=parent['center_xy_m']
    z=child['base_z_m']-parent['base_z_m']
    points=list(dict.fromkeys(tuple(p) for p in [*hull,*(child.get('_layout_contact_points') or [])]))
    # transform_polygon deliberately returns a convex hull and would discard
    # interior contact points, exactly where holes in a tabletop can occur.
    child_yaw=math.radians(child['yaw_deg']);cc,ss=math.cos(child_yaw),math.sin(child_yaw)
    world_points=[(child['center_xy_m'][0]+cc*x-ss*y,child['center_xy_m'][1]+ss*x+cc*y) for x,y in points]
    for xw,yw in world_points:
        x,y=c*(xw-cx)-s*(yw-cy),s*(xw-cx)+c*(yw-cy);heights=[]
        for a,b,d in row['triangles_xyz_m']:
            if not (min(a[0],b[0],d[0])-1e-7<=x<=max(a[0],b[0],d[0])+1e-7 and min(a[1],b[1],d[1])-1e-7<=y<=max(a[1],b[1],d[1])+1e-7):continue
            den=(b[1]-d[1])*(a[0]-d[0])+(d[0]-b[0])*(a[1]-d[1])
            if abs(den)<1e-12:continue
            u=((b[1]-d[1])*(x-d[0])+(d[0]-b[0])*(y-d[1]))/den
            v=((d[1]-a[1])*(x-d[0])+(a[0]-d[0])*(y-d[1]))/den
            if min(u,v,1-u-v)>=-1e-6:heights.append(u*a[2]+v*b[2]+(1-u-v)*d[2])
        if not heights or abs(z-max(heights))>.005001:
            return [{'reason':'measured_parent_surface_incompatible','height_m':z,'surface_height_m':max(heights) if heights else None,
                     'evidence_sha256':row['evidence_sha256']}]
    return []
