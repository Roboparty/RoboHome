"""Apply explicit task entity definitions to a copied, unchanged floor-plan shell.

The generated legacy furnishing template is retained as input provenance. It is
never silently pruned: this path requires a new explicit scene-generation task
and an exhaustive entity definition list in the request.
"""
import copy
import json
import shutil
from pathlib import Path
from stage_checkpoint import atomic_json,fingerprint
from joint_layout import load_request


def project(source,destination,request_path):
    source,destination=Path(source),Path(destination)
    request=load_request(request_path)
    source_manifest=json.loads((source/'composition_manifest.runtime.json').read_text())
    if request.get('floor_plan_sha256') and request['floor_plan_sha256']!=fingerprint(source_manifest['floor_plan']):
        raise ValueError('Requested frozen floor plan differs from source shell')
    if not request.get('entities'):return source
    if request.get('task_kind')!='scene_generation':
        raise ValueError('Explicit entity definitions require task_kind=scene_generation; robot task projection is unsupported')
    if {e['entity_id'] for e in request['entities']}!={e['entity_id'] for e in request['furniture']}:
        raise ValueError('Entity definitions and furniture requirements must match exactly')
    if destination.exists():
        receipt=json.loads((destination/'request_projection.json').read_text())
        if receipt['request_sha256']!=request['_sha256']:raise ValueError('Requested shell is frozen for another request')
        return destination
    destination.mkdir(parents=True)
    original=destination/'original_template';original.mkdir()
    for path in source.iterdir():
        if path.is_file() and path.suffix in ('.json','.blend'):
            # Job-private inputs need readable local modes. NAS metadata copying
            # can produce mode 000 even though the source bytes are readable.
            shutil.copyfile(path,original/path.name)
            shutil.copyfile(path,destination/path.name)
    manifest=json.loads((source/'composition_manifest.runtime.json').read_text())
    if request.get('floor_plan_sha256') and request['floor_plan_sha256']!=fingerprint(manifest['floor_plan']):
        raise ValueError('Requested frozen floor plan differs from generated shell')
    rooms={r['room_id']:r for r in manifest['floor_plan']['rooms']};entities=[]
    for definition in request['entities']:
        e=copy.deepcopy(definition);room=rooms[e['room_id']];x0,y0,x1,y1=room['bounds_m']
        for forbidden in ('dimensions_m','uniform_scale','asset_id','canonical_transform','canonical_front_axis'):
            if forbidden in e:raise ValueError('Entity definition contains asset-owned field '+forbidden)
        e['center_xy_m']=e.pop('preferred_center_xy_m',[(x0+x1)/2,(y0+y1)/2])
        e['yaw_deg']=e.pop('preferred_yaw_deg',0.)
        # These are interface placeholders only; joint search never uses them
        # as size constraints, and actual source dimensions replace them.
        e['dimensions_m']=[1.,1.,1.];e['base_z_m']=e.get('installation_height_m',0.)
        e['layout_slot_id']=e.get('layout_slot_id',e['role'])
        e['layout_authority']='explicit_scene_request_functional_entity'
        e['procedural_algorithm_only_slot_dimensions']=True
        e['asset_id']='request:unbound';entities.append(e)
    manifest['entities']=entities
    manifest['natural_language_task']=request['task_text']
    atomic_json(destination/'composition_manifest.runtime.json',manifest)
    sm=json.loads((source/'SceneManifest.v16.json').read_text())
    sm.update(natural_language_task=request['task_text'],entities=copy.deepcopy(entities),entity_count=len(entities),interaction_anchors=[])
    atomic_json(destination/'SceneManifest.v16.json',sm)
    task={'natural_language_task':request['task_text'],'task_kind':'scene_generation','entity_ids':[e['entity_id'] for e in entities],
          'relations':request.get('relations',[]),'physical_execution':'not_requested_not_run'}
    atomic_json(destination/'task_contract_v16.json',{'schema':'rhg.explicit_scene_task.v1','TaskSpec':task,
                'SpatialPlan':manifest['floor_plan'],'AssetRequirements':request['furniture'],'original_template':'original_template/task_contract_v16.json'})
    atomic_json(destination/'BenchmarkEpisode.v16.json',{'schema':'robohousegen.BenchmarkEpisode.v16','scene_id':manifest['scene_id'],
                'episode_id':manifest['scene_id']+'__scene_generation','task_spec':task,'bindings':{},'route_room_sequence':[],
                'success_conditions':[],'physical_execution':'not_run','original_template':'original_template/BenchmarkEpisode.v16.json'})
    atomic_json(destination/'request_projection.json',{'request_sha256':request['_sha256'],'floor_plan_sha256':fingerprint(manifest['floor_plan']),
                'source_scene':str(source),'source_entity_count':len(json.loads((source/'composition_manifest.runtime.json').read_text())['entities']),
                'requested_entity_count':len(entities),'task_source':'explicit_new_request','old_task_preserved':'original_template'})
    return destination
