"""Source-preserving kitchen completion and independent saved mesh readback.

Run through scene_workflow.py complete-kitchen. The input home is immutable;
the output is a scoped room revision, not a new whole-house certification.
"""
from array import array
import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import sys
import time


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('tree','scene','output','catalog'):parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    sys.path[:0]=[str(args.tree),str(args.tree/'engine')]
    from kitchen_completion_fallback import run_with_fallback
    from kitchen_completion_assets import digest,load_catalog
    from real_test.render_wholehouse import snapshot
    source_snapshot=snapshot(args.scene)
    catalog_sha=digest(args.catalog)
    def verify_integrity():
        if snapshot(args.scene)!=source_snapshot:raise ValueError('Original source scene changed')
        if digest(args.catalog)!=catalog_sha:raise ValueError('Catalog changed during completion')
        load_catalog(args.catalog)
    return run_with_fallback(lambda **kw:build_scene(args,**kw),args.output,verify_integrity)


def build_scene(args, core_only=False, fallback_reason=None):
    started=time.monotonic()
    root=args.tree
    code=root/'engine/source/scripts/internal/scene_generation/real_assets'
    sys.path[:0]=[str(root),str(code),str(code.parent),str(code.parent/'base'),str(root/'engine')]
    import bpy
    from mathutils import Matrix,Vector
    from kitchen_completion_assets import digest,load_catalog
    from kitchen_completion_layout import plan_completion
    from kitchen_completion_props import append_counter_props
    from kitchen_completion_fallback import OptionalGeometryFailure,core_layout
    import verify_scene_geometry as geometry
    from asset_import import load_module,mesh_bounds,material_record
    from real_test.render_wholehouse import load_inputs,snapshot,save

    if args.output.exists():raise ValueError('Output already exists: '+str(args.output))
    if args.output.resolve()==args.scene.resolve():raise ValueError('Output must differ from source')
    mp,manifest,blend=load_inputs(args)
    if manifest.get('kitchen_completion_revision'):
        raise ValueError('This scene already has a completion revision; use its recorded source scene for another run')
    source_snapshot=snapshot(args.scene)
    catalog,catalog_check=load_catalog(args.catalog)
    layout=core_layout(manifest,catalog,fallback_reason) if core_only else plan_completion(manifest,catalog)
    if not core_only:layout=append_counter_props(layout,catalog)
    poses={e['entity_id']:e for e in layout['existing_entities']}
    originals={e['entity_id']:copy.deepcopy(e) for e in manifest['entities']}
    room_ids={e['room_id'] for e in poses.values()}
    if len(room_ids)!=1:raise ValueError('Need one kitchen')
    rid=next(iter(room_ids))
    room=next(r for r in manifest['floor_plan']['rooms'] if r['room_id']==rid)
    wall=manifest['floor_plan'].get('wall_thickness_m',.2)/2
    rb=room['bounds_m'];inner=[rb[0]+wall,rb[1]+wall,rb[2]-wall,rb[3]-wall]
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    def obs(eid):return [o for o in bpy.context.scene.objects if o.type=='MESH' and o.get('entity_id')==eid]
    def fingerprint(o):
        h=hashlib.sha256(repr((o.type,tuple(tuple(r) for r in o.matrix_world),o.hide_render,
            tuple(s.material.name if s.material else None for s in o.material_slots))).encode())
        if o.type=='MESH':
            vs=array('f',[0.])*(3*len(o.data.vertices));o.data.vertices.foreach_get('co',vs)
            ix=array('i',[0])*len(o.data.loops);o.data.loops.foreach_get('vertex_index',ix)
            h.update(vs.tobytes());h.update(ix.tobytes())
            h.update(repr([(p.loop_start,p.loop_total,p.material_index) for p in o.data.polygons]).encode())
        return h.hexdigest()
    original_materials={slot.material.name:material_record(slot.material)['signature_sha256'] for obj in bpy.context.scene.objects for slot in obj.material_slots if slot.material}
    def verify_original_materials():
        for name,sha in original_materials.items():
            if name not in bpy.data.materials or material_record(bpy.data.materials[name])['signature_sha256']!=sha:
                raise ValueError('Original material graph changed: '+name)
    stable={o.name:fingerprint(o) for o in bpy.context.scene.objects if o.get('entity_id') not in poses}
    def verify_stable():
        if any(n not in bpy.data.objects or fingerprint(bpy.data.objects[n])!=s for n,s in stable.items()):
            raise ValueError('Non-kitchen object changed')
    def close(actual,expected,tol=.00003,optional=False):
        if max(abs(a-b) for x,y in zip(actual,expected) for a,b in zip(x,y))>tol:
            message='Actual imported/saved bbox differs: '+repr((actual,expected))
            if optional:
                verify_stable();verify_original_materials()
                raise OptionalGeometryFailure(message,dict(actual=actual,expected=expected))
            raise ValueError(message)
    stale=('real_dimension_layout','measured_wall_mount','floor_body_geometry_evidence','functional_fit_corrections',
        'wall_fit_correction_xy_m','wall_fit_remaining_gap_m','_adaptive_relations','operation_space_xy_m','front_clearance_box_xy_m')
    historical={}
    for eid,e in poses.items():
        old=originals[eid];objects=obs(eid)
        close(mesh_bounds(objects),old['world_bbox_m'])
        if any(o.parent for o in objects):raise ValueError('Existing kitchen has unexpected parents')
        if core_only:continue
        angle=math.radians(e['yaw_deg']-old['yaw_deg'])
        transform=Matrix.Translation((*e['center_xy_m'],e['base_z_m']))@Matrix.Rotation(angle,4,'Z')@Matrix.Translation(tuple(-v for v in (*old['center_xy_m'],old['base_z_m'])))
        for o in objects:o.matrix_world=transform@o.matrix_world
        bpy.context.view_layer.update()
        close(mesh_bounds(objects),e['world_bbox_m'])
        e['actual_center_xy_m']=list(transform@Vector((*old.get('actual_center_xy_m',old['center_xy_m']),old['base_z_m'])))[:2]
        if old.get('visual_footprint_polygon_xy_m'):
            e['visual_footprint_polygon_xy_m']=[list(transform@Vector((*p,old['base_z_m'])))[:2] for p in old['visual_footprint_polygon_xy_m']]
        e['contract_yaw_deg']=old.get('contract_yaw_deg',old['yaw_deg'])+e['yaw_deg']-old['yaw_deg']
        historical[eid]={k:e.pop(k) for k in stale if k in e}
    compositor=load_module('completion_native_compositor',code.parent/'base/blender_compose_asset_first_scene.py')
    imports=[]
    for e in layout['added_entities']:
        if e['entity_id'] in originals:raise ValueError('Added entity ID collides with input')
        category=e['category'];e['role']='small_appliance' if e['reviewed_installation']=='surface' else 'range_hood' if category=='range_hood' else 'cabinet'
        e['uniform_scale']=1.;e['source_dimensions_m']=list(e['dimensions_m'])
        e['binding_semantic_key']=category;e['procedural_kind']=category
        e['layout_relation']={'wall':'wall_mounted','surface':'on_surface','floor':'wall_flush_back'}[e['reviewed_installation']]
        e['layout_authority']='bounded_kitchen_completion'
        before=set(bpy.data.objects)
        record=compositor._import_entity(e)
        objects=[bpy.data.objects[n] for n in record['mesh_object_names']]
        for o in list(bpy.data.objects):
            if o not in before and o.type!='MESH':
                for child in list(o.children):
                    matrix=child.matrix_world.copy();child.parent=None;child.matrix_world=matrix
                bpy.data.objects.remove(o,do_unlink=True)
        if any(abs(a-b)>.00003 for a,b in zip(record['canonical_dimensions_m'],e['dimensions_m'])):
            raise ValueError('Reviewed canonical dimensions differ: '+e['entity_id'])
        # Planner boxes use bbox midpoints; native import anchors at hull centroid.
        # Correct only this rigid origin offset, never scale or reshape the asset.
        actual=mesh_bounds(objects);expected=e['world_bbox_m']
        delta=[expected[0][i]-actual[0][i] for i in range(3)]
        for o in objects:o.matrix_world=Matrix.Translation(delta)@o.matrix_world
        bpy.context.view_layer.update();close(mesh_bounds(objects),expected,optional=True)
        e['center_xy_m']=[record['center_xy_m'][i]+delta[i] for i in (0,1)]
        e['actual_center_xy_m']=list(e['center_xy_m'])
        e['visual_footprint_polygon_xy_m']=[[p[i]+delta[i] for i in (0,1)] for p in record['visual_footprint_polygon_xy_m']]
        e['import_origin_correction_m']=delta
        imports.append(dict(entity_id=e['entity_id'],source_runtime_sha256=e['runtime_sha256'],
            canonical_dimensions_m=record['canonical_dimensions_m'],rigid_origin_correction_m=delta,
            mesh_object_names=record['mesh_object_names'],source_materials_preserved=True))
        poses[e['entity_id']]=e
    for e in poses.values():
        f=e['world_front_vector_xy'];side=('W' if f[0]>0 else 'E') if abs(f[0])>.5 else ('S' if f[1]>0 else 'N')
        if e.get('reviewed_installation')!='surface':e['wall_anchor']=e['placement_side']=side
        e['applied_world_front_vector_xy']=f
        e['world_bbox_m']=[list(v) for v in mesh_bounds(obs(e['entity_id']))]
    verify_stable()
    verify_original_materials()
    materials={s.material.name:material_record(s.material)['signature_sha256'] for e in poses.values() for o in obs(e['entity_id']) for s in o.material_slots if s.material}
    args.output.mkdir(parents=True,exist_ok=False)
    # Relative structural metadata must continue to resolve in the new scene.
    reference=manifest['structural_material_manifest'];source_material=args.scene/reference['path']
    if digest(source_material)!=reference['sha256']:raise ValueError('Source structural material manifest changed')
    (args.output/'structural_material_manifest.json').write_bytes(source_material.read_bytes())
    reference['path']='structural_material_manifest.json'
    output_blend=args.output/(manifest['scene_id']+'.blend')
    bpy.ops.wm.save_as_mainfile(filepath=str(output_blend),relative_remap=False)
    bpy.ops.wm.open_mainfile(filepath=str(output_blend))
    verify_stable()
    verify_original_materials()
    for name,sha in materials.items():
        if material_record(bpy.data.materials[name])['signature_sha256']!=sha:raise ValueError('Furniture material graph changed')
    for eid,e in poses.items():close(mesh_bounds(obs(eid)),e['world_bbox_m'])

    meshes={eid:geometry.mesh_record(obs(eid)) for eid in poses}
    shell=geometry.mesh_record([o for o in bpy.context.scene.objects if o.type=='MESH' and not o.get('entity_id')])
    supports=[];contacts=[];pairs=[];surfaces=[]
    entities=dict(originals,**poses)
    for eid,r in meshes.items():
        e=poses[eid];mode=e.get('reviewed_installation') or geometry.installation_mode(e) or 'floor'
        if mode=='inset_sink':
            from native_kitchen_contract import verify_installed
            parent=e.get('supported_by_entity_id') or e['support_entity_id']
            def measured(k):
                q=meshes[k];row=entities[k]
                return dict(center_xy_m=row['actual_center_xy_m'],applied_yaw_deg=row['yaw_deg'],world_bbox_m=[q['low'],q['high']],mesh_object_names=q['names'])
            result=verify_installed(bpy,e,measured(eid),measured(parent),manifest)
            support=dict(entity_id=eid,installation=mode,passed=result['passed'],native_installation=result)
        elif mode=='wall':
            f=e['world_front_vector_xy'];axis=0 if abs(f[0])>.5 else 1
            extreme=r['low'][axis] if f[axis]>0 else r['high'][axis]
            direction=Vector((-f[0],-f[1],0));back=[v for v in r['vertices'] if abs(v[axis]-extreme)<.005]
            gaps=[]
            for v in back[::max(1,len(back)//64)][:64]:
                hit,_,_,distance=shell['bvh'].ray_cast(v-direction*.002,direction,.10)
                gaps.append(None if hit is None else distance-.002)
            support=geometry.wall_installation_readback(eid,gaps)
        elif mode=='surface':
            parent=e['supported_by_entity_id'];q=meshes[parent]
            low=r['low'][2];bottom=[v for v in r['vertices'] if v.z<=low+.002];gaps=[]
            for v in bottom[::max(1,len(bottom)//64)][:64]:
                hit,_,_,_=q['bvh'].ray_cast(Vector((v.x,v.y,low+.01)),Vector((0,0,-1)),.03)
                gaps.append(None if hit is None else low-hit.z)
            support=dict(entity_id=eid,installation=mode,support_entity_id=parent,passed=bool(gaps) and all(g is not None and -.001<=g<=.005001 for g in gaps),gaps_m=gaps)
        elif mode=='floor':
            low=r['low'][2];bottom=[v for v in r['vertices'] if v.z<=low+.005];gaps=[]
            for v in bottom[::max(1,len(bottom)//128)][:128]:
                hit,_,_,_=shell['bvh'].ray_cast(Vector((v.x,v.y,low+.02)),Vector((0,0,-1)),.2)
                gaps.append(None if hit is None else low-hit.z)
            support=dict(entity_id=eid,installation=mode,passed=bool(gaps) and all(g is not None and abs(g)<=.005001 for g in gaps),gaps_m=gaps)
        else:raise ValueError('Unsupported completion installation '+mode)
        supports.append(support)
        bad=[];hits=r['bvh'].overlap(shell['bvh'])
        for ta,tb in hits:
            for point in geometry.intersection_points([r['vertices'][k] for k in r['triangles'][ta]],[shell['vertices'][k] for k in shell['triangles'][tb]]):
                allowed=abs(point.z-r['low'][2])<=.005001 and r['low'][2]<=.005001
                if mode=='wall':allowed=allowed or abs(point[axis]-extreme)<=.005001
                if not allowed:bad.append(list(point))
            if len(bad)>=30:break
        contacts.append(dict(entity_id=eid,passed=not bad,blocking_intersections_m=bad[:30]))
        if e.get('category')=='kitchen_counter' and eid not in originals:
            gaps=[];top=r['high'][2]
            for i in range(9):
                for j in range(9):
                    x=r['low'][0]+(r['high'][0]-r['low'][0])*(i+.5)/9;y=r['low'][1]+(r['high'][1]-r['low'][1])*(j+.5)/9
                    hit,_,_,_=r['bvh'].ray_cast(Vector((x,y,top+.02)),Vector((0,0,-1)),.05)
                    gaps.append(None if hit is None else top-hit.z)
            surfaces.append(dict(entity_id=eid,samples=81,passed=all(g is not None and abs(g)<.005 for g in gaps),gaps_m=gaps))
    for eid,r in meshes.items():
        for other,e in entities.items():
            if eid==other or (other in poses and other<eid):continue
            ob=e['world_bbox_m'];depth=[min(r['high'][i],ob[1][i])-max(r['low'][i],ob[0][i]) for i in range(3)]
            row=dict(entities=[eid,other],passed=min(depth)<=.005001,minimum_aabb_depth_m=min(depth))
            if not row['passed']:
                q=meshes.get(other) or geometry.mesh_record(obs(other));points=[]
                for ta,tb in r['bvh'].overlap(q['bvh']):
                    points.extend(list(v) for v in geometry.intersection_points([r['vertices'][k] for k in r['triangles'][ta]],[q['vertices'][k] for k in q['triangles'][tb]]))
                    if len(points)>=30:break
                # Preserve only the pre-existing source-certified inset pair exception.
                native=any(k in originals and geometry.installation_mode(originals[k])=='inset_sink'
                    and (originals[k].get('supported_by_entity_id') or originals[k].get('support_entity_id'))==v
                    and originals[k].get('native_kitchen_installation',{}).get('passed') for k,v in ((eid,other),(other,eid)))
                row.update(passed=not points or native,intersection_points_m=points[:30],native_inset_residual=bool(points and native))
            pairs.append(row)
    checks=supports+contacts+pairs+surfaces
    geometry_report=dict(schema='rhg.kitchen-completion-mesh-check.v1',passed=all(r['passed'] for r in checks),
        supports=supports,shell_contacts=contacts,entity_pairs=pairs,added_worktop_samples=surfaces,
        scope='Reopened actual mesh support and surface intersections; native authored inset residual retained; dynamic doors and closed-volume containment not certified')
    save(args.output/'kitchen_completion_geometry.json',geometry_report)
    if not geometry_report['passed']:
        if snapshot(args.scene)!=source_snapshot:raise ValueError('Original source scene changed')
        if not core_only and layout['added_entities']:
            raise OptionalGeometryFailure('Saved completion mesh checks failed',geometry_report)
        raise ValueError('Core mesh checks failed; inspect kitchen_completion_geometry.json')
    manifest['entities']=[poses.get(e['entity_id'],e) for e in manifest['entities']]+layout['added_entities']
    for e in manifest['entities']:
        if e['entity_id'] in poses:e.update(poses[e['entity_id']])
    historical['root']={k:manifest.pop(k) for k in ('kitchen_layout_revision','room_completeness') if k in manifest}
    save(args.output/'parent_kitchen_evidence.json',dict(status='historical_not_certification_of_revision',evidence=historical))
    binding=dict(source_scene=str(args.scene),source_blend_sha256=digest(blend),source_manifest_sha256=digest(mp),
        catalog_sha256=digest(args.catalog),implementation_sha256={n:digest(root/n) for n in ('complete_kitchen_scene.py','kitchen_completion_layout.py','kitchen_completion_assets.py','kitchen_completion_fallback.py','kitchen_completion_props.py')})
    manifest['kitchen_completion_revision']=dict(binding,room_id=rid,wholehouse_qualified=False,
        added_entity_ids=[e['entity_id'] for e in layout['added_entities']],
        core_only_fallback=core_only,fallback_reason=fallback_reason)
    save(args.output/'composition_manifest.runtime.json',manifest)
    save(args.output/'kitchen_completion_layout.json',layout)
    save(args.output/'kitchen_completion_catalog_check.json',catalog_check)
    receipt=dict(schema='rhg.kitchen-completion-scene.v1',**binding,output_blend_sha256=digest(output_blend),
        output_manifest_sha256=digest(args.output/'composition_manifest.runtime.json'),
        saved_mesh_checks_passed=True,other_objects_unchanged=True,other_object_count=len(stable),
        source_materials_preserved=True,original_material_graph_signatures=original_materials,
        original_material_graphs_verified_before_import_after_import_and_reopen=True,
        other_object_fingerprint_scope=['type','matrix_world','hide_render','material_slot_names','mesh_vertex_coordinates','mesh_loop_vertex_indices','polygon_loop_spans_and_material_indices'],
        other_object_fingerprint_excludes=['UVs','modifiers','constraints','general_custom_properties'],
        imported_material_check_scope='Native importer retains source materials; signatures verify save/reopen consistency',
        core_only_fallback=core_only,fallback_reason=fallback_reason,wholehouse_qualified=False,imports=imports,
        elapsed_seconds=time.monotonic()-started,metrics=layout['metrics'])
    if snapshot(args.scene)!=source_snapshot:raise ValueError('Original source scene changed')
    save(args.output/'kitchen_completion_receipt.json',receipt)
    print(json.dumps(receipt,ensure_ascii=False),flush=True)


if __name__=='__main__':main()
