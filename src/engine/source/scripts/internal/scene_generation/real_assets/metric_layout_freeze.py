"""One immutable numeric source for the blueprint, imports and reopen audit."""
import html
import copy
import json
import math
import os
from pathlib import Path
import subprocess
import time

from stage_checkpoint import atomic_json,fingerprint,HashMemo,subprocess_timeout
from source_support import rectangle,transform_polygon

FIELDS=('entity_id','asset_id','asset_sha256','runtime_path','runtime_sha256','canonical_path',
        'canonical_transform','canonical_front_axis','source_dimensions_m','dimensions_m',
        'center_xy_m','base_z_m','yaw_deg','uniform_scale','source_dependency_sha256',
        'supported_by_entity_id','support_entity_id','layout_relation','room_id','role','source_visual_footprint_polygon_xy_m',
        'prepared_source_frame_contract','source_geometry_probe_key','pool_candidate_key','units','up_axis',
        'style_attribute_consumption','support_height_hypothesis','mounting_height_policy','native_kitchen_pair',
        'selected_support_surface','source_support_geometry','source_support_plane_offset_m',
        'operation_space_xy_m','room_inner_bounds_m','layout_slot_id','wall_anchor',
        'derived_support_relation','floor_cover_ancestor_height_delta_m','floor_cover_contact_evidence','measured_wall_mount',
        'floor_body_geometry_evidence')


def numeric(manifest):
    return {'schema':'rhg.frozen_metric_layout.v1','scene_id':manifest['scene_id'],
            'floor_plan':manifest['floor_plan'],'request':manifest.get('joint_request'),
            'structural_constraint_evidence':manifest.get('joint_layout_constraint_evidence'),
            'coordinate_contract':{'units':'metres','up_axis':'+Z','yaw':'degrees_counterclockwise_about_Z',
                'position':'visual_footprint_centroid_XY_and_lowest_source_vertex_Z',
                'transform_order':'canonical_source_transform_then_native_yaw_then_XY_translation_and_bottom_Z'},
            'entities':[{**{k:e[k] for k in FIELDS if k in e},
                'position_xyz_m':[*e['center_xy_m'],e['base_z_m']],
                'installation':installation(e)} for e in manifest['entities']]}


def installation(entity):
    from source_support import support_mode
    mode=support_mode(entity) or 'floor'
    return {'mode':mode,'parent_entity_id':entity.get('supported_by_entity_id') or entity.get('support_entity_id'),
            'static_geometry_evidence':'selected_support_surface' if entity.get('selected_support_surface') else 'requires_independent_assembly_readback',
            'wall_fasteners':'unknown' if mode=='wall' else 'not_applicable',
            'load_capacity':'unknown','friction':'unknown','dynamic_stability':'not_tested'}


def assembly_source_policy(scene,spec):
    """Describe the immutable source and the separately verified Z derivation.

    No general pose repair is authorized. A derived pose must retain the raw
    freeze, translate the complete movable subtree only along Z within four
    float32 ULP, and pass the original nonnegative 10 micrometre contact gate.
    """
    return {'source':'metric_layout_spec.json','metric_layout_sha256':fingerprint(spec),
        'entity_count':len(spec['entities']),'frozen_pose_rewrite_allowed':False,
        'frozen_files_sha256':{name:HashMemo().digest(Path(scene)/name) for name in
            ('metric_layout_spec.json','metric_freeze_receipt.json')},
        'pose_derivation_policy':{'scope':'finite_precision_floor_cover_support_z_only',
            'maximum_float32_ulps':4,'max_contact_gap_m':1e-5,'negative_contact_gap_allowed':False,
            'unchanged':['XY','yaw','scale','native_dimensions','native_mesh','support_relations','room'],
            'required_evidence':['support_reconciliation_input.json','support_reconciliation.json',
                'support_reconciliation_seal.json','support_reconciliation_reopen.json'],
            'requires_fresh_saved_scene_and_native_source_readback':True,
            'physical_qualification':False}}


def assembly_input(scene,composition):
    """Use the sealed layout values at the assembly boundary; reject any drift."""
    scene=Path(scene)
    spec=json.loads((scene/'metric_layout_spec.json').read_text())
    receipt=json.loads((scene/'metric_freeze_receipt.json').read_text())
    if fingerprint(spec)!=receipt['metric_layout_sha256']:
        raise ValueError('Frozen metric layout hash changed before assembly')
    if numeric(composition)!=spec:
        raise ValueError('Assembly input differs from frozen metric layout')
    frozen={e['entity_id']:e for e in spec['entities']}
    for entity in composition['entities']:
        row=frozen[entity['entity_id']]
        entity.update({key:row[key] for key in FIELDS if key in row})
    atomic_json(scene/'assembly_numeric_source.json',assembly_source_policy(scene,spec))
    return composition


def freeze(scene,manifest,request_path,*,blender=None):
    scene=Path(scene);spec=numeric(manifest);path=scene/'metric_layout_spec.json'
    if path.exists() and json.loads(path.read_text())!=spec:
        if not (manifest.get('support_reconciliation') or {}).get('corrections'):
            raise ValueError('Frozen metric layout exists with different assets or poses')
        original=json.loads(path.read_text())
        receipt=json.loads((scene/'metric_freeze_receipt.json').read_text())
        if (HashMemo().digest(request_path)!=receipt.get('request_sha256')
                or receipt.get('request_sha256')!=(original.get('request') or {}).get('sha256')):
            raise ValueError('Derived resume request differs from original frozen request')
        result=verify_frozen(scene,blender=blender)
        if not result['passed']:
            raise ValueError('Derived resume failed frozen metric verification: '+str(result['failures']))
        # Reuse the original blueprint/spec/receipt verbatim after real readback.
        return
    atomic_json(path,spec)
    (scene/'original_scene_request.json').write_bytes(Path(request_path).read_bytes())
    rooms=spec['floor_plan']['rooms'];scale=65;pad=40
    x0=min(r['bounds_m'][0] for r in rooms);y0=min(r['bounds_m'][1] for r in rooms)
    x1=max(r['bounds_m'][2] for r in rooms);y1=max(r['bounds_m'][3] for r in rooms)
    w=(x1-x0)*scale+2*pad;h=(y1-y0)*scale+2*pad
    def point(p):return f'{(p[0]-x0)*scale+pad:.3f},{h-pad-(p[1]-y0)*scale:.3f}'
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.0f}" height="{h:.0f}" viewBox="0 0 {w} {h}">',
           '<rect width="100%" height="100%" fill="#fcfaf5"/>',
           f'<metadata>{html.escape(json.dumps({"metric_layout_sha256":fingerprint(spec),"units":"metres"}))}</metadata>']
    for room in rooms:
        a,b,c,d=room['bounds_m'];points=[(a,b),(c,b),(c,d),(a,d)]
        parts.append(f'<polygon points="{" ".join(point(p) for p in points)}" fill="none" stroke="#243949" stroke-width="2"/>')
        tx,ty=point([(a+c)/2,d-.18]).split(',')
        parts.append(f'<text x="{tx}" y="{ty}" font-size="10" text-anchor="middle" fill="#243949">{html.escape(room["room_id"])}</text>')
    openings=list(spec['floor_plan'].get('doors',[]))+[o for o in spec['floor_plan'].get('topology_adjacencies',[]) if o.get('open_connection')]
    for opening in openings+list(spec['floor_plan'].get('windows',[])):
        interval=opening.get('door_interval_m') or opening.get('open_interval_m') or opening.get('window_interval_m')
        if not interval:continue
        lo,hi=interval;line=opening['wall_line_m']
        ends=[(line,lo),(line,hi)] if opening['wall_orientation']=='V' else [(lo,line),(hi,line)]
        color='#4b90b8' if 'window_interval_m' in opening else '#cf8b47'
        parts.append(f'<polyline points="{" ".join(point(p) for p in ends)}" stroke="#fcfaf5" stroke-width="6"/>')
        parts.append(f'<polyline points="{" ".join(point(p) for p in ends)}" stroke="{color}" stroke-width="2"><title>{html.escape(opening.get("window_id") or opening.get("door_id") or "open passage")}</title></polyline>')
    for zone in (spec.get('structural_constraint_evidence') or {}).get('door_swing_keepouts',[]):
        lo,hi=zone['bbox_m'];points=[(lo[0],lo[1]),(hi[0],lo[1]),(hi[0],hi[1]),(lo[0],hi[1])]
        parts.append(f'<polygon points="{" ".join(point(p) for p in points)}" fill="#db7777" fill-opacity=".2" stroke="#a33" stroke-dasharray="4 3"><title>{html.escape(zone["portal_id"])} swing keepout</title></polygon>')
    for entity in spec['entities']:
        parts.append(f'<g id="{html.escape(entity["entity_id"])}"><title>{html.escape(entity["entity_id"]+" | "+entity["asset_id"])} | native scale 1</title>')
        footprint=transform_polygon(entity['source_visual_footprint_polygon_xy_m'],entity) if entity.get('source_visual_footprint_polygon_xy_m') else rectangle(entity)
        parts.append(f'<polygon points="{" ".join(point(p) for p in footprint)}" fill="#75aaa7" fill-opacity=".45" stroke="#30646b"/>')
        x,y=point(entity['center_xy_m']).split(',')
        parts.append(f'<text x="{x}" y="{y}" font-size="8" text-anchor="middle">{html.escape(entity["role"])}</text></g>')
    parts.append('</svg>');(scene/'blueprint.svg').write_text('\n'.join(parts))
    from support_blueprint import write as write_support_blueprint
    write_support_blueprint(scene,spec)
    atomic_json(scene/'metric_freeze_receipt.json',{'metric_layout_sha256':fingerprint(spec),'request_sha256':manifest['joint_request']['sha256'],
                'entities':len(spec['entities']),'scale_policy':'native_no_shrink','blueprint_source':'metric_layout_spec.json'})


def validate_derivation_contract(spec,current,report,input_manifest=None):
    """Validate the narrow Z algebra independently of receipt byte binding."""
    from support_reconciliation import (float32_step, contact_precision_budget, REPAIR_BUDGET_FLOOR_M,
                                        LEGACY_BUDGET_BASIS, FLOOR_BUDGET_BASIS)
    frozen={e['entity_id']:e for e in spec['entities']}
    original={e['entity_id']:e for e in (input_manifest or spec)['entities']}
    if input_manifest is not None and numeric(input_manifest)!=spec:raise ValueError('derived_input_not_frozen')
    if set(original)!=set(frozen):raise ValueError('derived_input_inventory')
    current_numeric=numeric(current)
    for key in spec.keys()-{'entities'}:
        if current_numeric.get(key)!=spec[key]:raise ValueError('derived_strict_'+key)
    actual={e['entity_id']:e for e in current_numeric['entities']}
    if len(actual)!=len(current['entities']) or set(actual)!=set(frozen):
        raise ValueError('derived_entity_inventory')
    parents={}
    for identifier,row in original.items():
        values=[row[k] for k in ('support_entity_id','supported_by_entity_id','parent_entity_id') if row.get(k) is not None]
        if len(set(values))>1 or any(v not in frozen for v in values):raise ValueError('derived_support_parent')
        parents[identifier]=values[0] if values else None
    for identifier in parents:
        seen=set();node=identifier
        while node is not None:
            if node in seen:raise ValueError('derived_support_cycle')
            seen.add(node);node=parents[node]
    corrections=report.get('corrections')
    if not isinstance(corrections,list) or not corrections:raise ValueError('derived_corrections_missing')
    offsets={};roots=set()
    for correction in corrections:
        root=correction.get('entity_id');parent=correction.get('parent_entity_id')
        if root not in frozen or root in roots:raise ValueError('derived_duplicate_or_unknown_root')
        roots.add(root);row=frozen[root];relation=row.get('derived_support_relation') or {}
        if (parents[root]!=parent or parent not in frozen or frozen[parent].get('role') not in ('rug','carpet')
                or relation.get('source')!='actual_floor_cover_mesh_and_furniture_bottom_contacts'
                or relation.get('added_support_parent_entity_id')!=parent):raise ValueError('derived_root_support')
        closure={root}
        while True:
            expanded=closure|{e for e,p in parents.items() if p in closure}
            if expanded==closure:break
            closure=expanded
        moved=correction.get('moved_entity_ids')
        if not isinstance(moved,list) or len(set(moved))!=len(moved) or set(moved)!=closure:
            raise ValueError('derived_support_closure')
        if closure & offsets.keys():raise ValueError('derived_duplicate_child')
        delta=correction.get('applied_world_z_translation_m')
        scale=max(abs(row['base_z_m']),abs(row['base_z_m']+row['dimensions_m'][2]))
        budget=4*float32_step(scale)
        if report.get('repair_budget_basis') in (LEGACY_BUDGET_BASIS, FLOOR_BUDGET_BASIS):
            bounds=correction.get('before_world_bbox_m')
            parent_bounds=correction.get('before_parent_world_bbox_m')
            for value in (bounds,parent_bounds):
                if (not isinstance(value,list) or len(value)!=2
                        or any(not isinstance(p,list) or len(p)!=3 for p in value)
                        or any(type(v) not in (int,float) or not math.isfinite(v) for p in value for v in p)
                        or any(value[0][i]>value[1][i] for i in range(3))):
                    raise ValueError('derived_precision_world_bounds')
            budget=contact_precision_budget(max(abs(p[2]) for p in bounds),
                max(abs(p[2]) for p in parent_bounds),bounds[0][2],
                floor_m=REPAIR_BUDGET_FLOOR_M if report.get('repair_budget_basis')==FLOOR_BUDGET_BASIS else 0.)
        if (type(delta) not in (int,float) or not math.isfinite(delta) or not 0<delta<=budget
                or correction.get('repair_budget_m')!=budget):raise ValueError('derived_precision_budget')
        for stage in ('before','after'):
            measurement=correction.get(stage,{})
            gaps=measurement.get('gaps_m')
            if (not isinstance(gaps,list) or not gaps or any(type(g) not in (int,float) or not math.isfinite(g) for g in gaps)
                    or measurement.get('sample_count')!=len(gaps)):
                raise ValueError('derived_'+stage+'_contact_missing')
            if stage=='before' and min(gaps)>=0:raise ValueError('derived_before_not_negative')
            if stage=='after' and (not measurement.get('passed') or any(not 0<=g<=1e-5 for g in gaps)):
                raise ValueError('derived_after_contact_range')
        proofs=correction.get('object_readbacks',{})
        if not proofs or {p.get('entity_id') for p in proofs.values()}!=closure:raise ValueError('derived_object_closure')
        for proof in proofs.values():
            before,after=proof.get('before_matrix'),proof.get('after_matrix')
            identity=[[float(i==j) for j in range(4)] for i in range(4)]
            if before!=identity:raise ValueError('derived_before_matrix')
            expected=copy.deepcopy(identity);expected[2][3]=delta
            if after!=expected:raise ValueError('derived_matrix_delta')
        for identifier in closure:
            from source_support import explicit_wall_mount
            item=original[identifier]
            if (explicit_wall_mount(item) or item.get('layout_slot_id')=='kitchen_sink'
                    or item.get('support_type') in ('wall','inset','suspended','multi_support')
                    or item.get('support_mode') in ('wall','wall_fixed','inset_sink')
                    or item.get('source_articulation') or item.get('mount_on_entity_id')):
                raise ValueError('derived_fixed_or_articulated_child')
            offsets[identifier]=delta
    expected=copy.deepcopy(frozen)
    current_rows={e['entity_id']:e for e in current['entities']}
    for identifier,row in expected.items():
        for key in ('parent_entity_id','support_type','support_mode','source_articulation','mount_on_entity_id'):
            if original[identifier].get(key)!=current_rows[identifier].get(key):
                raise ValueError('derived_strict_'+key+':'+identifier)
        row['base_z_m']+=offsets.get(identifier,0.)
        row['position_xyz_m']=[*row['center_xy_m'],row['base_z_m']]
        parent_delta=offsets.get(parents[identifier],0.)
        if parent_delta and row.get('selected_support_surface'):
            row['selected_support_surface']['surface_z_world_m']+=parent_delta
        if actual[identifier].keys()!=row.keys():raise ValueError('derived_strict_field_inventory:'+identifier)
        for key,value in row.items():
            if key in ('base_z_m','position_xyz_m'):continue
            if actual[identifier].get(key)!=value:raise ValueError('derived_strict_'+key+':'+identifier)
        if not math.isfinite(actual[identifier]['base_z_m']) or abs(actual[identifier]['base_z_m']-row['base_z_m'])>1e-9:
            raise ValueError('derived_base_delta:'+identifier)
    return expected


def _verified_derivation(scene,spec,current,saved,blender,timeout_retry=None):
    memo=HashMemo();read=lambda name:json.loads((scene/name).read_text())
    seal=read('support_reconciliation_seal.json');report=read('support_reconciliation.json')
    expected_names={'support_reconciliation.json','support_reconciliation_input.json',
        'composition_manifest.runtime.json','SceneManifest.v16.json','asset_binding_report.json',
        'real_asset_import_audit.json','blender_report.json','metric_layout_spec.json','metric_freeze_receipt.json',
        'assembly_numeric_source.json'}
    if seal.get('schema')!='rhg.support_reconciliation_seal.v1' or set(seal.get('files',{}))!=expected_names:
        raise ValueError('derived_seal_inventory')
    if seal.get('metric_layout_sha256')!=fingerprint(spec):raise ValueError('derived_frozen_hash')
    if any(memo.digest(scene/name)!=value for name,value in seal['files'].items()):raise ValueError('derived_artifact_hash')
    for name in ('support_reconciliation.py','blender_replace_render.py','metric_layout_freeze.py'):
        if seal.get('producer_code',{}).get(name)!=memo.digest(Path(__file__).with_name(name)):
            raise ValueError('derived_producer_hash')
    audit=read('real_asset_import_audit.json');manifest=read('SceneManifest.v16.json')
    if any(r!=report for r in (current.get('support_reconciliation'),audit.get('support_reconciliation'),manifest.get('support_reconciliation'))):
        raise ValueError('derived_receipt_copies_differ')
    if current.get('scene_manifest_v16')!=manifest:raise ValueError('derived_embedded_manifest')
    if numeric(read('support_reconciliation_input.json'))!=spec:raise ValueError('derived_input_not_frozen')
    if read('assembly_numeric_source.json')!=assembly_source_policy(scene,spec):raise ValueError('derived_policy_binding')
    blend=scene/(current['scene_id']+'.blend');blend_hash=memo.digest(blend)
    if seal.get('scene_sha256')!=blend_hash or saved.get('blend_sha256')!=blend_hash:
        raise ValueError('derived_scene_hash')
    if (saved.get('import_audit_sha256')!=memo.digest(scene/'real_asset_import_audit.json') or saved.get('passed') is not True
            or saved.get('metric_layout_readback',{}).get('frozen_layout_sha256')!=memo.digest(scene/'metric_layout_spec.json')):
        raise ValueError('derived_saved_readback_binding')
    expected=validate_derivation_contract(spec,current,report,read('support_reconciliation_input.json'))
    if not blender:raise ValueError('derived_fresh_blender_readback_required')
    env=dict(os.environ,CUDA_VISIBLE_DEVICES='',PYTHONDONTWRITEBYTECODE='1')
    env.pop('PYTHONPATH',None);env.pop('PYTHONHOME',None)
    command=[str(blender),'--background','--factory-startup','--disable-autoexec','--threads','2','--python-exit-code','1',
             '--python',str(Path(__file__).with_name('support_reconciliation.py')),'--',str(scene.resolve())]
    timeout=subprocess_timeout('RHG_SUPPORT_REOPEN_TIMEOUT_S')
    retry=timeout_retry if timeout_retry is not None else {}
    with (scene/'support_reconciliation_reopen.log').open('w') as log:
        attempt_started=time.monotonic()
        try:
            for attempt in range(2):
                # A killed worker may have left a partial or stale proof.
                (scene/'support_reconciliation_reopen.json').unlink(missing_ok=True)
                try:
                    completed=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,env=env,
                                             timeout=timeout*(attempt+1))
                except subprocess.TimeoutExpired:
                    if attempt:raise
                    retry.update(first_elapsed_s=time.monotonic()-attempt_started,
                                 second_elapsed_s=0.,succeeded=False)
                    log.write('\ntimeout_retry: restarting with doubled timeout\n');log.flush()
                    attempt_started=time.monotonic()
                    continue
                proof=read('support_reconciliation_reopen.json')
                if completed.returncode or not proof.get('passed') or proof.get('scene_sha256')!=blend_hash:
                    raise ValueError('derived_actual_reopen_failed:'+str(proof.get('error')))
                if retry:retry['succeeded']=True
                break
        finally:
            if retry:
                retry['second_elapsed_s']=time.monotonic()-attempt_started
                log.write('\n'+json.dumps({'timeout_retry':retry})+'\n')
    return expected


def verify_frozen(scene,*,blender=None):
    scene=Path(scene);spec=json.loads((scene/'metric_layout_spec.json').read_text())
    current=json.loads((scene/'composition_manifest.runtime.json').read_text());actual=numeric(current)
    errors=[];timeout_retry={}
    receipt_path=scene/'metric_freeze_receipt.json'
    if not receipt_path.is_file() or json.loads(receipt_path.read_text()).get('metric_layout_sha256')!=fingerprint(spec):
        errors.append('original_frozen_metric_hash_changed')
    saved=json.loads((scene/'saved_blend_verification.json').read_text())
    expected={e['entity_id']:e for e in spec['entities']}
    if (current.get('support_reconciliation') or {}).get('corrections'):
        try:
            expected=_verified_derivation(scene,spec,current,saved,blender,timeout_retry)
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as error:
            errors.append('support_derivation:'+str(error))
    if spec['floor_plan']!=actual['floor_plan']:errors.append('wall_door_window_topology_changed')
    lookup={e['entity_id']:e for e in actual['entities']}
    for e in spec['entities']:
        e=expected[e['entity_id']]
        a=lookup.get(e['entity_id'])
        if a is None:errors.append('missing:'+e['entity_id']);continue
        for key in ('asset_id','asset_sha256','runtime_sha256','canonical_transform','yaw_deg','uniform_scale'):
            if a.get(key)!=e.get(key):errors.append(key+':'+e['entity_id'])
        if math.dist(a['center_xy_m'],e['center_xy_m'])>.002:errors.append('center:'+e['entity_id'])
        if abs(a['base_z_m']-e['base_z_m'])>1e-9:errors.append('bottom_z:'+e['entity_id'])
        if a.get('selected_support_surface')!=e.get('selected_support_surface'):errors.append('support_region:'+e['entity_id'])
        if any(abs(x-y)>max(.002,.002*abs(y)) for x,y in zip(a['dimensions_m'],e['dimensions_m'])):errors.append('dimensions:'+e['entity_id'])
    measured=saved.get('metric_layout_readback')
    if not measured or not measured['passed']:errors.append('independent_saved_blend_metric_readback_failed')
    result={'passed':not errors,'failures':errors,'metric_layout_sha256':fingerprint(spec),'saved_blend_metric_readback':measured}
    if timeout_retry:result['timeout_retry']=timeout_retry
    atomic_json(scene/'metric_layout_verification.json',result)
    return result


def export_consumed_attributes(scene,release_path):
    """Copy exact producer records for the selected variants, without rewriting fields."""
    from style_attribute_consumer import load_attribute_releases
    scene=Path(scene);memo=HashMemo();loaded=load_attribute_releases(release_path)
    releases=getattr(loaded,'releases',[loaded])
    manifest=json.loads((scene/'composition_manifest.runtime.json').read_text())
    consumed=[e for e in manifest['entities'] if e.get('style_attribute_consumption')]
    wanted={e['style_attribute_consumption']['record_id']:e for e in consumed if e['style_attribute_consumption'].get('record_id')}
    release_hashes={release.sha256 for release in releases}
    if any(e['style_attribute_consumption']['release_sha256'] not in release_hashes for e in wanted.values()):
        raise ValueError('Consumed attribute release changed before packaging')
    lines=[];found=set()
    for release in releases:
        with release.path.open('rb') as stream:
            for line in stream:
                if not line.strip():continue
                row=json.loads(line)
                if row['record_id'] not in wanted:continue
                entity=wanted[row['record_id']]
                if (row['asset_id']!=entity['asset_id'] or row['identity']['source']['value']['sha256']!=entity['asset_sha256']
                        or entity['style_attribute_consumption']['release_sha256']!=release.sha256):
                    raise ValueError('Consumed attribute source differs from bound asset')
                lines.append(line);found.add(row['record_id'])
    if found!=set(wanted):raise ValueError('Missing consumed attribute records')
    target=scene/'consumed_attribute_records.jsonl';payload=b''.join(lines)
    if target.exists() and target.read_bytes()!=payload:raise ValueError('Consumed records are already frozen differently')
    target.write_bytes(payload)
    receipt={'schema':'rhg.consumed_attribute_records.v1','record_schema':'1.0.0','source_release':str(release_path),
        'source_release_sha256':memo.digest(release_path),
        'source_releases':[{'path':str(r.path),'sha256':r.sha256,'scope_sha256':r.scope} for r in releases],
        'copied_records':len(found),'records_sha256':memo.digest(target),
        'record_ids':sorted(found),'fields_copied_verbatim':True}
    receipt['entity_denominator']=len(manifest['entities'])
    receipt['matched_entity_count']=sum(bool(e['style_attribute_consumption'].get('record_id')) for e in consumed)
    receipt['outside_release_scope']=[{'entity_id':e['entity_id'],'asset_id':e['asset_id'],
        'reason':e['style_attribute_consumption'].get('match_status')} for e in consumed if not e['style_attribute_consumption'].get('record_id')]
    receipt['attribute_warnings']=[{'entity_id':e['entity_id'],'warnings':e['style_attribute_consumption']['warnings']}
        for e in consumed if e['style_attribute_consumption'].get('warnings')]
    atomic_json(scene/'attribute_consumption_receipt.json',receipt)
    return receipt
