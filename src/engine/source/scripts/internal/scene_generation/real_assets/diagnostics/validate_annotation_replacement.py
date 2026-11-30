"""Exercise generated annotations through maintained selection, preparation and import."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

CODE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE))


def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(4*1024*1024),b''):
            digest.update(block)
    return digest.hexdigest()


def write(path,value):
    from stage_checkpoint import atomic_json
    atomic_json(path,value)


def stage(name,command,out,env):
    log=out/(name+'.log')
    started=time.monotonic()
    print(json.dumps({'event':'stage_start','name':name,'command':command,'log':str(log)}),flush=True)
    with log.open('w') as stream:
        result=subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,env=env,timeout=900)
    receipt={'name':name,'command':command,'exit_code':result.returncode,'elapsed_s':round(time.monotonic()-started,3),'log':str(log)}
    print(json.dumps({'event':'stage_done',**receipt}),flush=True)
    return receipt


def assemble(manifest_path,out):
    import bpy
    from mathutils import Vector
    import asset_import
    import usd_material_compat
    manifest=json.loads(manifest_path.read_text())
    comp=asset_import.load_module('annotation_validation_compositor',CODE.parent/'base/blender_compose_asset_first_scene.py')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    receipts=[]
    for entity in manifest['entities']:
        asset_import.validate_entities([entity])
        measured=comp._import_entity(entity)
        meshes=[bpy.data.objects[name] for name in measured['mesh_object_names']]
        measured['source_reflection_winding_correction']=asset_import.correct_verified_reflection_winding(entity,meshes)
        compatibility=usd_material_compat.apply_source_material_compatibility(entity,meshes,bpy)
        actual=measured['canonical_dimensions_m']
        expected=entity['dimensions_m']
        errors=[abs(a-b) for a,b in zip(actual,expected)]
        target=[-math.sin(math.radians(entity['contract_yaw_deg'])),math.cos(math.radians(entity['contract_yaw_deg']))]
        if entity['binding_semantic_key']=='bed':
            target=[-value for value in target]
        alignment=sum(a*b for a,b in zip(target,measured['applied_world_front_vector_xy']))
        passed=(all(error<=max(.003,.01*dimension) for error,dimension in zip(errors,expected))
                and abs(measured['world_min_z_m']-entity['base_z_m'])<1e-5 and alignment>1-1e-6)
        receipts.append({'asset_id':entity['asset_id'],'entity_id':entity['entity_id'],'passed':passed,
            'annotation_status':entity.get('annotation_status'),'annotation_source':entity.get('annotation_source'),
            'annotation_import_contract':entity.get('annotation_import_contract'),
            'dimension_errors_m':errors,'target_front_xy':target,'front_alignment_dot':alignment,
            'physical_front_semantic_acceptance':'candidate_evidence_reused_not_independently_confirmed',
            'material_compatibility':compatibility,'measurement':measured})
    for image in bpy.data.images:
        if image.source=='FILE' and image.filepath:
            if not image.has_data:
                image.reload()
    bpy.ops.file.pack_all()
    scene=bpy.context.scene
    scene.render.engine='CYCLES'
    scene.cycles.device='CPU'
    scene.cycles.samples=8
    scene.cycles.use_denoising=True
    scene.render.resolution_x=scene.render.resolution_y=512
    scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG'
    scene.world=bpy.data.worlds.new('AnnotationPreviewWorld')
    scene.world.use_nodes=True
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value=(.22,.22,.22,1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.3
    scene.view_settings.view_transform='AgX'
    all_meshes=[obj for obj in bpy.data.objects if obj.type=='MESH']
    for receipt in receipts:
        measured=receipt['measurement']
        meshes=[bpy.data.objects[name] for name in measured['mesh_object_names']]
        low,high=asset_import.mesh_bounds(meshes)
        center=Vector([(a+b)/2 for a,b in zip(low,high)])
        span=max(b-a for a,b in zip(low,high))
        front=Vector((*receipt['target_front_xy'],0))
        side=Vector((front.y,-front.x,0))
        for obj in all_meshes:
            obj.hide_render=obj not in meshes
        lights=[]
        for name,offset,power in [('Key',front*1.5-side*1.2+Vector((0,0,2)),600),
                                  ('Fill',-front+side+Vector((0,0,1.5)),200)]:
            bpy.ops.object.light_add(type='AREA',location=center+offset*span)
            light=bpy.context.object
            light.name=name
            light.rotation_euler=(center-light.location).to_track_quat('-Z','Y').to_euler()
            light.data.energy=power*span*span
            light.data.shape='DISK'
            light.data.size=span*1.5
            lights.append(light)
        bpy.ops.object.camera_add(location=center+front*span*2.5+side*span*.9+Vector((0,0,span)))
        camera=bpy.context.object
        camera.rotation_euler=(center-camera.location).to_track_quat('-Z','Y').to_euler()
        camera.data.type='ORTHO'
        camera.data.ortho_scale=span*1.6
        scene.camera=camera
        path=out/(receipt['entity_id']+'.png')
        scene.render.filepath=str(path)
        bpy.ops.render.render(write_still=True)
        receipt['preview']={'path':str(path),'sha256':sha(path),'view':'annotated_front_oblique'}
        bpy.data.objects.remove(camera,do_unlink=True)
        for light in lights:
            bpy.data.objects.remove(light,do_unlink=True)
    for obj in all_meshes:
        obj.hide_render=False
    blend=out/'annotation_replacement_preview.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(blend))
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    imported_ids={str(obj.get('entity_id')) for obj in bpy.data.objects if obj.type=='MESH' and obj.get('entity_id')}
    report={'schema':'rhg.generated_annotation_actual_import.v1','passed':all(r['passed'] for r in receipts)
            and imported_ids=={e['entity_id'] for e in manifest['entities']},
        'actual_unique_assets':len({r['asset_id'] for r in receipts}),'actual_entities':len(receipts),
        'procedural_fallback':0,'saved_reopened_entity_ids':sorted(imported_ids),'blend':str(blend),
        'blend_sha256':sha(blend),'records':receipts,'scope':'static_selected_asset_import_not_full_scene_or_physics'}
    write(out/'actual_import.json',report)
    print(json.dumps({'passed':report['passed'],'actual_entities':len(receipts),'blend':str(blend)}),flush=True)
    if not report['passed']:
        raise SystemExit(1)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--blender',type=Path,default=Path(os.environ.get('RHG_BLENDER','blender')))
    parser.add_argument('--assemble-manifest',type=Path)
    parser.add_argument('--registry',type=Path)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None)
    args.out.mkdir(parents=True,exist_ok=True)
    if args.assemble_manifest:
        assemble(args.assemble_manifest,args.out)
        return
    if args.index is None:
        parser.error('--index is required')
    if args.registry is None:
        parser.error('--registry is required')
    from annotation_retrieval import AnnotationIndex,merge_candidates
    import bind_fixed_layout as binding
    from source_probe_contract import implementation_signature,configure_preparation_context,parse_blender_version
    index=AnnotationIndex(args.index)
    index_before=sha(args.index)
    registry=args.registry
    registry_before=sha(registry)
    pool,cold=merge_candidates([],args.index,args.out/'candidate_cache')
    _,warm=merge_candidates([],args.index,args.out/'candidate_cache')
    records=index.records()
    source_by_id={record['asset_id']:record for record in records}
    assert len({record['asset_id'] for record in records})==index.count()==20048
    assert all(candidate['annotation_status']==source_by_id[candidate['asset_id']]['annotation_status']
               and candidate['annotation_source']==source_by_id[candidate['asset_id']]['annotation_source'] for candidate in pool)
    version_output=subprocess.check_output([str(args.blender),'--version'],text=True)
    version=parse_blender_version(version_output)
    mdl_paths=[path for path in os.environ.get('RHG_MDL_SEARCH_PATH','').split(os.pathsep) if path]
    configure_preparation_context(mdl_paths,version)
    signature=implementation_signature(CODE,CODE.parent)
    env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','RHG_MDL_SEARCH_PATH':os.pathsep.join(mdl_paths),'RHG_ASSET_SELECTION_POLICY':'legacy_weighted'}
    os.environ.update({key:env[key] for key in ('RHG_MDL_SEARCH_PATH','RHG_ASSET_SELECTION_POLICY')})
    specs=[('cabinet',[1,.5,2]),('bed',[1.6,2.1,.8]),('sofa',[2,.9,.9]),('dining_chair',[.5,.5,.9]),
           ('table',[1.4,.8,.75]),('television',[1.2,.2,.8]),('vase',[.2,.2,.35]),('lamp',[.4,.4,.8])]
    slots=[]
    choices=[]
    for position,(role,dims) in enumerate(specs):
        slot={'entity_id':'sample_'+str(position)+'_'+role,'role':role,'room_id':'test','layout_slot_id':role,
            'dimensions_m':dims,'center_xy_m':[4*(position%4),4*(position//4)],'base_z_m':0,'yaw_deg':90*(position%4)}
        rows=index.search(role,dims,200)
        rows=[row for row in rows if not row['annotation_replacement_blockers']
              and not source_by_id[row['asset_id']].get('generation_eligible') and Path(row['canonical_path']).is_file()]
        if not rows:
            raise ValueError('no usable candidate outside old ACTIVE pool for '+role)
        slots.append(slot)
        choices.append(rows[:20])
    probe=args.out/'source_geometry_probe.json'
    stages=[]
    selected=[]
    prior_by_entity={}
    for attempt in range(12):
        selected=[]
        for slot,rows in zip(slots,choices):
            candidates=binding.apply_geometry_probe(rows,json.loads(probe.read_text()) if probe.is_file() else {'records':[]},signature)
            candidate,scale,dims,rejected=binding.choose_candidate(slot,candidates,seed=20261012,scene_id='annotation_validation',
                preferred_identity=prior_by_entity.get(slot['entity_id']))
            entity=binding.preparation_entity(slot,candidate,scale,dims)
            entity['selection_rejections']=rejected
            selected.append(entity)
            prior_by_entity[slot['entity_id']]=binding.stable_identity(candidate)
        request=args.out/('preparation_attempt_'+str(attempt)+'.json')
        write(request,{'entities':selected})
        receipt=stage('prepare_'+str(attempt),[str(args.blender),'-b','--threads','4','--python',str(CODE/'probe_selected_assets.py'),
            '--','--manifest',str(request),'--out',str(probe),'--helpers-dir',str(CODE.parent)],args.out,env)
        stages.append(receipt)
        result=json.loads(probe.read_text())
        print(json.dumps({'event':'preparation_selection_result','attempt':attempt,
            'selected':[{'asset_id':entity['asset_id'],'entity_id':entity['entity_id'],
                'passed':result['lookup'][result['entity_sources'][entity['entity_id']]]['passed']} for entity in selected]}),flush=True)
        if result['passed']:
            break
    else:
        raise ValueError('selected source preparation could not resolve all roles; see preserved failures')
    final=[]
    for slot,rows,prior in zip(slots,choices,selected):
        candidates=binding.apply_geometry_probe(rows,result,signature)
        preferred=binding.stable_identity(next(row for row in candidates if row['asset_id']==prior['asset_id']))
        candidate,scale,dims,rejected=binding.choose_candidate(slot,candidates,seed=20261012,scene_id='annotation_validation',
            preferred_identity=preferred,require_prepared=True)
        entity=binding.preparation_entity(slot,candidate,scale,dims)
        entity['selection_rejections']=rejected
        final.append(entity)
    manifest=args.out/'selected_annotations_manifest.json'
    write(manifest,{'entities':final,'schema':'rhg.annotation_replacement_validation.v1'})
    repeated=stage('prepare_repeat',[str(args.blender),'-b','--threads','4','--python',str(CODE/'probe_selected_assets.py'),
        '--','--manifest',str(manifest),'--out',str(probe),'--helpers-dir',str(CODE.parent)],args.out,env)
    stages.append(repeated)
    reuse=json.loads(probe.read_text())
    keys={reuse['entity_sources'][entity['entity_id']] for entity in final}
    reused_count=sum(reuse['lookup'][key].get('cache_hit') is True for key in keys)
    stage_result=stage('assemble',[str(args.blender),'-b','--threads','4','--python',str(Path(__file__).resolve()),
        '--','--assemble-manifest',str(manifest),'--out',str(args.out)],args.out,env)
    stages.append(stage_result)
    actual=json.loads((args.out/'actual_import.json').read_text()) if (args.out/'actual_import.json').is_file() else {}
    summary={'schema':'rhg.annotation_retrieval_replacement_validation.v1','passed':actual.get('passed') is True
        and reused_count==len(keys) and sha(args.index)==index_before and sha(registry)==registry_before,
        'searchable_completed':index.count(),'original_status_and_source_preserved':True,'candidate_cache_cold':cold,'candidate_cache_warm':warm,
        'actual_imported':actual.get('actual_unique_assets',0),'outside_old_active_pool':len(final),
        'requested_roles':[role for role,_ in specs],'geometry_cache_reused':reused_count,
        'index_sha256_before':index_before,'index_sha256_after':sha(args.index),
        'formal_registry_sha256_before':registry_before,'formal_registry_sha256_after':sha(registry),
        'model_calls':0,'annotation_statuses_promoted':0,'stages':stages,'actual_import':str(args.out/'actual_import.json')}
    write(args.out/'validation_summary.json',summary)
    print(json.dumps(summary,indent=2),flush=True)
    if not summary['passed']:
        raise SystemExit(1)


if __name__=='__main__':
    main()
