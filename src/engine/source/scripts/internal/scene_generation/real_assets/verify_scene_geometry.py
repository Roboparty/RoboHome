"""Independent saved-scene mesh support and intersection readback; never moves objects."""
import argparse
import hashlib
import itertools
import json
import math
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))


def installation_mode(entity):
    from source_support import explicit_wall_mount, support_mode
    mode = support_mode(entity)
    return 'wall' if mode is None and explicit_wall_mount(entity) else mode


def wall_installation_readback(entity_id, gaps):
    limit = .010001
    return {'entity_id':entity_id, 'installation':'wall',
            'passed':bool(gaps) and all(g is not None and -.005 <= g <= limit for g in gaps),
            'back_surface_wall_gaps_m':gaps, 'maximum_installation_gap_m':limit,
            'fasteners_and_load':'unknown'}


def mesh_record(objects):
    from mathutils.bvhtree import BVHTree
    vertices, triangles = [], []
    for obj in objects:
        offset = len(vertices)
        vertices.extend(obj.matrix_world @ v.co for v in obj.data.vertices)
        obj.data.calc_loop_triangles()
        triangles.extend(tuple(offset+i for i in t.vertices) for t in obj.data.loop_triangles)
    return {'vertices': vertices, 'triangles': triangles,
            'bvh': BVHTree.FromPolygons(vertices, triangles, all_triangles=True),
            'low': [min(v[k] for v in vertices) for k in range(3)],
            'high': [max(v[k] for v in vertices) for k in range(3)],
            'names': [o.name for o in objects]}


def intersection_points(a,b):
    """Triangle edge/plane intersections, including coplanar contained vertices."""
    from mathutils.geometry import intersect_ray_tri
    points=[]
    na=(a[1]-a[0]).cross(a[2]-a[0]);nb=(b[1]-b[0]).cross(b[2]-b[0])
    if na.length>1e-12 and nb.length>1e-12 and na.normalized().cross(nb.normalized()).length<1e-5 and max(abs(na.normalized().dot(v-a[0])) for v in b)<1e-6:
        # Coplanar triangle clipping. No convexification of a whole source mesh.
        axis=max(range(3),key=lambda k:abs(na[k]));axes=[k for k in range(3) if k!=axis]
        def cross2(p,q,r):return (q[axes[0]]-p[axes[0]])*(r[axes[1]]-p[axes[1]])-(q[axes[1]]-p[axes[1]])*(r[axes[0]]-p[axes[0]])
        sign=1 if cross2(*b)>=0 else -1
        poly=list(a)
        for start,end in zip(b,b[1:]+b[:1]):
            clipped=[]
            for p,q in zip(poly,poly[1:]+poly[:1]):
                dp,dq=sign*cross2(start,end,p),sign*cross2(start,end,q)
                if dp>=-1e-9:clipped.append(p)
                if (dp>=0)!=(dq>=0) and abs(dp-dq)>1e-12:clipped.append(p+(q-p)*(dp/(dp-dq)))
            poly=clipped
            if not poly:break
        return poly
    for first,second in ((a,b),(b,a)):
        for p,q in zip(first,first[1:]+first[:1]):
            delta=q-p
            if delta.length<1e-10:continue
            hit=intersect_ray_tri(*second,delta,p,True)
            if hit is not None and (hit-p).dot(delta)>=-1e-8 and (hit-p).length<=delta.length+1e-6:
                points.append(hit)
    return points


def audit(scene,report_name='independent_saved_geometry.json'):
    import bpy
    from mathutils import Vector
    from types import SimpleNamespace
    from source_support import polygon_hull,support_mode
    from surface_contact_readback import validate
    started=time.monotonic()
    frozen=json.loads((scene/'metric_layout_spec.json').read_text())
    original=json.loads((scene/'composition_manifest.runtime.json').read_text())
    audit=json.loads((scene/'real_asset_import_audit.json').read_text())
    blend=scene/(frozen['scene_id']+'.blend')
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    from door_leaf_fallback import validate_saved
    door_readback=validate_saved(bpy,original)
    entities={e['entity_id']:e for e in original['entities']}
    records={eid:mesh_record([o for o in bpy.context.scene.objects if o.type=='MESH' and o.get('entity_id')==eid]) for eid in entities}
    shell=mesh_record([bpy.data.objects[n] for n in audit['shell_geometry_sha256']])
    measured={eid:{'entity_id':eid,'mesh_object_names':r['names'],'world_bbox_m':[r['low'],r['high']]} for eid,r in records.items()}
    import_measurements={m['entity_id']:m for m in audit['measurements']}
    verified=json.loads((scene/'saved_blend_verification.json').read_text())
    if not verified.get('passed'):raise ValueError('Saved geometry signatures and metric readback must pass first')
    for eid,r in records.items():
        hull=polygon_hull([(v.x,v.y) for v in r['vertices']])
        twice_area=sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(hull,hull[1:]+hull[:1]))
        center=[sum((a[k]+b[k])*(a[0]*b[1]-b[0]*a[1]) for a,b in zip(hull,hull[1:]+hull[:1]))/(3*twice_area) for k in (0,1)]
        measured[eid].update(center_xy_m=center,applied_yaw_deg=import_measurements[eid]['applied_yaw_deg'],
            orientation_evidence='import_transform_record_with_independently_verified_saved_geometry_signature')
    supports=[];failures=[];cache={}
    for eid,e in entities.items():
        mode=installation_mode(e);r=records[eid]
        parent=e.get('supported_by_entity_id') or e.get('support_entity_id')
        if mode=='surface':
            try:
                result=validate(bpy,dict(e),measured[eid],measured[parent],SimpleNamespace(_polygon_hull=polygon_hull),cache)
            except ValueError as error:
                result=getattr(error,'support_diagnostic',{'passed':False,'error':str(error)})
            result=dict(result,entity_id=eid,installation='surface')
        elif mode in ('wall','inset_sink'):
            if mode=='inset_sink':
                from native_kitchen_contract import verify_installed
                try:
                    verify_installed(bpy,dict(e),measured[eid],measured[parent],original)
                    result={'entity_id':eid,'installation':mode,'passed':True,'native_fit_readback':measured[eid]}
                except Exception as error:
                    result={'entity_id':eid,'installation':mode,'passed':False,'error':str(error)}
            else:
                # Wall-adjacent installation geometry, not fastener/load qualification.
                side=e['wall_anchor'];axis=0 if side in ('W','E') else 1
                extreme=r['low'][axis] if side in ('W','S') else r['high'][axis]
                direction=Vector((-1,0,0) if side=='W' else (1,0,0) if side=='E' else (0,-1,0) if side=='S' else (0,1,0))
                back=[v for v in r['vertices'] if abs(v[axis]-extreme)<=.005]
                values=[]
                for v in back[::max(1,len(back)//64)][:64]:
                    hit,normal,index,distance=shell['bvh'].ray_cast(v-direction*.002,direction,.10)
                    values.append(None if hit is None else distance-.002)
                result=wall_installation_readback(eid,values)
        else:
            low=r['low'][2];bottom=[v for v in r['vertices'] if v.z<=low+.005]
            selected=bottom[::max(1,len(bottom)//128)][:128]
            gaps=[]
            for v in selected:
                hit,normal,index,distance=shell['bvh'].ray_cast(Vector((v.x,v.y,low+.02)),Vector((0,0,-1)),.2)
                gaps.append(None if hit is None else low-hit.z)
            result={'entity_id':eid,'installation':'floor','bottom_z_m':low,'passed':bool(gaps) and all(g is not None and abs(g)<=.005001 for g in gaps),
                    'floor_contact_gaps_m':gaps,'sample_count':len(gaps),'tolerance_m':.005001}
        supports.append(result)
        if not result['passed']:failures.append({'support':eid,'detail':result})
    pairs=[];separated=0
    for a,b in itertools.combinations(entities,2):
        ra,rb=records[a],records[b]
        depths=[min(ra['high'][k],rb['high'][k])-max(ra['low'][k],rb['low'][k]) for k in range(3)]
        if min(depths)<-1e-6:
            separated+=1;continue
        hits=ra['bvh'].overlap(rb['bvh'])
        ea,eb=entities[a],entities[b]
        parent_a=ea.get('supported_by_entity_id') or ea.get('support_entity_id')
        parent_b=eb.get('supported_by_entity_id') or eb.get('support_entity_id')
        child=ea if parent_a==b else eb if parent_b==a else None
        allowed='none'
        if child and support_mode(child)=='inset_sink':allowed='authored_native_inset_verified_separately'
        elif min(depths)<=.005001:allowed='contact_within_5mm'
        points=[];permitted_floor_cover_contacts=0
        floor_cover_other=eb if ea['role']=='rug' else ea if eb['role']=='rug' else None
        if hits and allowed=='none':
            for ta,tb in hits:
                pts=intersection_points([ra['vertices'][k] for k in ra['triangles'][ta]],
                                        [rb['vertices'][k] for k in rb['triangles'][tb]])
                if child and support_mode(child)=='surface':
                    pts=[p for p in pts if abs(p.z-child['base_z_m'])>.005001]
                if floor_cover_other and floor_cover_other.get('base_z_m',0)<=.005001:
                    remaining=[p for p in pts if abs(p.z-floor_cover_other.get('base_z_m',0))>.005001]
                    permitted_floor_cover_contacts+=len(pts)-len(remaining);pts=remaining
                points.extend(list(p) for p in pts)
                if len(points)>30:break
        result={'entities':[a,b],'aabb_overlap_depth_m':depths,'triangle_overlap_pairs':len(hits),
                'allowed_contact':allowed,'intersection_points_outside_allowed_contact_m':points,
                'actual_floor_cover_contact_points_within_5mm':permitted_floor_cover_contacts,
                'passed':not points}
        pairs.append(result)
        if not result['passed']:failures.append({'collision':result})
    shell_contacts=[]
    for eid,e in entities.items():
        r=records[eid];hits=r['bvh'].overlap(shell['bvh']);bad=[];permitted=0
        mode=installation_mode(e)
        for ta,tb in hits:
            points=intersection_points([r['vertices'][k] for k in r['triangles'][ta]],
                                       [shell['vertices'][k] for k in shell['triangles'][tb]])
            for point in points:
                allowed=abs(point.z-r['low'][2])<=.005001 and r['low'][2]<=.005001
                if mode=='wall':
                    side=e['wall_anchor'];axis=0 if side in ('W','E') else 1
                    back=r['low'][axis] if side in ('W','S') else r['high'][axis]
                    allowed=allowed or abs(point[axis]-back)<=.005001
                if allowed:permitted+=1
                elif len(bad)<30:bad.append(list(point))
            if len(bad)>=30:break
        row={'entity_id':eid,'triangle_overlap_pairs':len(hits),'permitted_floor_or_mount_contact_points':permitted,
             'blocking_intersection_points_m':bad,'passed':not bad}
        shell_contacts.append(row)
        if bad:failures.append({'shell_collision':eid,'detail':row})
    from functional_layout_readback import audit as functional_audit
    functional=functional_audit(scene,dict(original,floor_plan=frozen['floor_plan']),records)
    if functional and not functional['passed']:failures.append({'functional_layout':functional['failures']})
    report={'schema':'rhg.independent_saved_geometry.v1','passed':not failures,'entity_count':len(entities),
            'pair_denominator':len(entities)*(len(entities)-1)//2,'aabb_separated_pairs':separated,
            'remaining_pair_readbacks':pairs,'shell_collision_readbacks':shell_contacts,'support_readbacks':supports,'failures':failures,
            'metric_file_sha256':hashlib.sha256((scene/'metric_layout_spec.json').read_bytes()).hexdigest(),
            'elapsed_s':time.monotonic()-started,'pose_modified':False,
            'collision_scope':'actual_static_mesh_surface_intersections; closed_volume_containment_and_dynamics_not_certified',
            'physical_stability':'not_tested'}
    if Path(report_name).name!=report_name:raise ValueError('Report name must be a basename')
    report['door_leaf_fallback_readback']=door_readback
    (scene/report_name).write_text(json.dumps(report,indent=2))
    print(json.dumps({'passed':report['passed'],'failures':[{'support':x.get('support'),'collision':x.get('collision',{}).get('entities')} for x in failures],'elapsed_s':report['elapsed_s']}))
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--scene',required=True,type=Path)
    parser.add_argument('--report-name',default='independent_saved_geometry.json')
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    if not audit(args.scene,args.report_name)['passed']:raise RuntimeError('Independent saved geometry audit failed')
