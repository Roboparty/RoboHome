#!/usr/bin/env python3
"""Prepare every metadata-ready candidate in a frozen household-role catalog."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import rhg_paths
import argparse,atexit,copy,hashlib,json,os,socket,sqlite3,subprocess,sys,time,traceback,tempfile,shutil
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
CODE=ROOT/'scripts/internal/scene_generation/real_assets'
sys.path.insert(0,str(CODE))
from stage_checkpoint import atomic_json,HashMemo,fingerprint,subprocess_timeout
_RUNTIME_RELEASE_HASHES=HashMemo()

def read(path):return json.loads(Path(path).read_text())

def freeze_runtime_release(rows,path,allow_substitutes=False):
    """Freeze optional derived runtimes while retaining original source identity."""
    memo=HashMemo();path=Path(path).resolve();identity=memo.digest(path);indexed={}
    for line in path.read_text().splitlines():
        if not line.strip():continue
        record=json.loads(line);indexed.setdefault(record['asset_id'],[]).append(record)
    for row in rows:
        matches=indexed.get(row['asset_id'],[])
        if len(matches)!=1:
            row['runtime_release_rejection']='no_unique_runtime_release_match';continue
        record=matches[0];source=Path(row['canonical_path']);runtime=Path(record['library_locator'])
        try:
            source_sha=memo.digest(source)
            if not record.get('file_and_dependency_integrity_verified'):
                raise ValueError('runtime_release_integrity_unqualified')
            original_locator=record.get('original_library_locator') or record.get('source_locator')
            if not original_locator or memo.digest(original_locator)!=source_sha:
                raise ValueError('runtime_release_original_source_mismatch')
            if record.get('uses_substitute') and not allow_substitutes:
                raise ValueError('runtime_release_material_substitution_disallowed')
            runtime_sha=memo.digest(runtime)
            if runtime_sha==memo.digest(row.get('runtime_path') or source):continue
            provenance=Path(record['repair_provenance_manifest'])
            row['runtime_release_selection']={'release_path':str(path),'release_sha256':identity,
                'original_candidate_key':row['pool_candidate_key'],'source_sha256':source_sha,
                'original_runtime_path':str(row.get('runtime_path') or source),
                'original_runtime_sha256':memo.digest(row.get('runtime_path') or source),
                'runtime_path':str(runtime),'runtime_sha256':runtime_sha,
                'repair_provenance_manifest':str(provenance),'repair_provenance_sha256':memo.digest(provenance),
                'repair_status':record.get('repair_status'),'uses_substitute':bool(record.get('uses_substitute')),
                'source_catalog_runtime_eligibility':record.get('source_runtime_eligibility'),
                'appearance_qualification':'requires_new_evidence_for_this_runtime'}
            row['pool_candidate_key']=fingerprint({'original':row['pool_candidate_key'],'runtime_sha256':runtime_sha,'release_sha256':identity})
        except (OSError,KeyError,ValueError) as error:row['runtime_release_rejection']=str(error)
    return {'path':str(path),'sha256':identity,'allow_material_substitutes':allow_substitutes,
        'changed_runtime_count':sum('runtime_release_selection' in r for r in rows),
        'rejected_count':sum('runtime_release_rejection' in r for r in rows)}


def activate_runtime_release(row,pair_root=None,config=None):
    if row.get('runtime_release_rejection'):raise ValueError(row['runtime_release_rejection'])
    selected=row.get('runtime_release_selection')
    if not selected:return row
    memo=_RUNTIME_RELEASE_HASHES
    for path,expected in ((selected['release_path'],selected['release_sha256']),
        (row['canonical_path'],selected['source_sha256']),(selected['runtime_path'],selected['runtime_sha256']),
        (selected['repair_provenance_manifest'],selected['repair_provenance_sha256'])):
        if memo.digest(path)!=expected:raise ValueError('frozen_runtime_release_identity_changed')
    row['runtime_path']=selected['runtime_path'];row['runtime_sha256']=selected['runtime_sha256']
    row['runtime_provenance']=copy.deepcopy(selected)
    row['runtime_material_fidelity_unverified']=True
    if not pair_root:raise ValueError('runtime_release_material_pair_qualification_required')
    folder=Path(pair_root)/'cases'/row['pool_candidate_key'];proof_path=folder/'pair_result.json'
    proof=read(proof_path);process=read(folder/'process.json');case=read(folder/'case.json')
    if (process.get('exit_code')!=0 or not proof.get('passed') or proof.get('schema')!='rhg.runtime_material_pair.v1'
            or proof.get('case_sha256')!=memo.digest(folder/'case.json')
            or proof.get('source_sha256')!=selected['source_sha256']
            or proof.get('runtime_sha256')!=selected['runtime_sha256']
            or proof.get('canonical_transform')!=row['canonical_transform']
            or proof.get('original',{}).get('mesh_signatures')!=proof.get('repaired',{}).get('mesh_signatures')
            or not proof.get('original',{}).get('mesh_signatures')):
        raise ValueError('runtime_release_material_pair_not_qualified')
    expected_original=selected.get('original_runtime_sha256') or case['original_runtime_sha256']
    if memo.digest(case['original_runtime'])!=expected_original:raise ValueError('runtime_release_reference_runtime_changed')
    for path,expected in proof.get('dependencies',{}).items():
        if memo.digest(path)!=expected:raise ValueError('runtime_release_pair_dependency_changed')
    from official_mdl_adapter import runtime_identity
    pipeline=hashlib.sha256(json.dumps(runtime_identity(config),sort_keys=True).encode()).hexdigest()
    for side in ('original','repaired'):
        declared=proof[side].get('material_pipeline_sha256')
        if declared and declared!=pipeline:raise ValueError('runtime_release_pair_material_pipeline_changed')
    row['runtime_material_fidelity_unverified']=False
    row['runtime_material_pair_qualification']={'path':str(proof_path),'sha256':memo.digest(proof_path),
        'scope':'exact_imported_geometry_UV_normals_material_assignment_and_pixel_bound_node_graph',
        'MDL_lossless_equivalence':False}
    if row.get('annotation_overlay'):
        row['annotation_overlay']['runtime_evidence_reused']=False
        row['annotation_overlay']['runtime_variant_requires_new_evidence']=True
    for key in ('texture_derivative_plan','source_support_geometry','source_geometry_probe_key',
                'source_material_pipeline_sha256','probe_implementation_sha256','prepared_source_frame_contract','prepared_material_artifact'):
        row.pop(key,None)
    receipt=row.get('annotation_dimension_consumption')
    if receipt:
        receipt.setdefault('previous_runtime_dimension_decision',copy.deepcopy(receipt))
        receipt.update(action='hint',reason='new_runtime_variant_requires_current_measurement',comparable=False)
    return row


def initialize(args):
    args.pool.mkdir(parents=True,exist_ok=False)
    config=read(args.config)
    with sqlite3.connect(args.catalog.resolve().as_uri()+'?mode=ro',uri=True) as db:
        catalog_report=json.loads(db.execute("SELECT value FROM metadata WHERE key='report'").fetchone()[0])
        rows=[json.loads(r[0]) for r in db.execute('SELECT metadata_json FROM candidates ORDER BY candidate_key')]
    roles=set(args.role or catalog_report['required_roles']);pending=[];ready=[]
    for row in rows:
        matching=set(row['catalog_roles']) & roles
        if not matching:continue
        if row['catalog_state']!='placement_candidate_unprepared':
            pending.append({'asset_id':row['asset_id'],'roles':sorted(matching),'state':row['catalog_state'],
                'blockers':row.get('annotation_replacement_blockers',[])});continue
        variants=[row]
        if row.get('source_component_provenance'):
            reflected=copy.deepcopy(row);reflected['canonical_transform'][0]*=-1
            reflected['pool_counter_reflection']=True;variants.append(reflected)
        for variant in variants:
            variant['pool_candidate_key']=fingerprint([variant['asset_id'],variant['canonical_path'],
                variant.get('canonical_transform'),variant.get('canonical_front_axis'),variant.get('runtime_path')])
            ready.append(variant)
    unique={r['pool_candidate_key']:r for r in ready};ready=list(unique.values())
    runtime_release=freeze_runtime_release(ready,args.runtime_release_manifest,args.allow_material_substitutes) if args.runtime_release_manifest else None
    (args.pool/'tasks').mkdir();(args.pool/'results').mkdir()
    for index,start in enumerate(range(0,len(ready),8)):
        atomic_json(args.pool/'tasks'/f'{index:05d}.json',ready[start:start+8])
    atomic_json(args.pool/'pending_metadata.json',pending)
    atomic_json(args.pool/'configuration.json',config)
    atomic_json(args.pool/'manifest.json',{'schema':'rhg.prepared_pool_build.v1','created_at':time.time(),
        'catalog_path':str(args.catalog),'catalog_sha256':HashMemo().digest(args.catalog),
        'source_metadata_identity':catalog_report['source_metadata_identity'],'roles':sorted(roles),
        'candidate_count':len(ready),'task_count':len(list((args.pool/'tasks').glob('*.json'))),
        'metadata_pending_rows':len(pending),'fixed_denominator':True,'runtime_release':runtime_release,
        'qualification':'source_import_material_geometry_support; final_scene_acceptance_still_required'})
    print(json.dumps(read(args.pool/'manifest.json')),flush=True)

def worker(args):
    from stable_pipeline import child_environment
    from annotation_overlay import apply_overlay
    from bind_fixed_layout import (apply_orientation_overrides,preparation_entity,apply_geometry_probe,
        prepared_candidate,semantic_match)
    from unified_asset_catalog import refresh_verified_roles
    from texture_derivatives import plan_candidates
    from source_probe_contract import configure_preparation_context,implementation_signature
    from support_contact_cache import apply_records,implementation_signature as support_signature
    from source_support import support_geometry_prepared
    config=read(args.pool/'configuration.json');meta=read(args.pool/'manifest.json')
    if args.blender:config['blender']=args.blender
    if getattr(args,'gpu',None) is not None:config['gpu']=args.gpu
    config['python']=sys.executable
    env=child_environment(config,args.pool/'worker_runtime'/str(os.getpid()))
    env['RHG_MATERIAL_PHASE']='offline_prepare'
    env['RHG_PREPARED_MATERIAL_ROOT']=str(args.pool/'material_libraries')
    if args.material_artifact_index:env['RHG_PREPARED_MATERIAL_INDEX']=str(args.material_artifact_index)
    material_index=read(args.material_artifact_index) if args.material_artifact_index else {}
    version=subprocess.check_output([config['blender'],'--version'],text=True,
        timeout=subprocess_timeout('RHG_BLENDER_VERSION_TIMEOUT_S')).splitlines()[0].removeprefix('Blender ')
    env['RHG_PREPARATION_BLENDER_VERSION']=version
    os.environ.update(env)
    local_lookup=None
    if not meta.get('source_attribute_release'):
        local_lookup=Path(tempfile.mkdtemp(prefix='rhg_pool_lookup_'))/'annotation.sqlite3'
        atexit.register(shutil.rmtree,local_lookup.parent,ignore_errors=True)
        # The main lookup is read-only; only the small per-worker dimension cache is mutable.
        local_lookup.symlink_to(args.lookup.resolve())
        shutil.copy2(str(args.lookup)+'.json',str(local_lookup)+'.json')
    configure_preparation_context(config['mdl_search_paths'],version)
    signature=implementation_signature(CODE,CODE.parent)
    for task in sorted((args.pool/'tasks').glob('*.json')):
        work=args.pool/'results'/task.stem
        try:work.mkdir()
        except FileExistsError:continue
        atomic_json(work/'worker.json',{'pid':os.getpid(),'host':socket.gethostname(),'status':'running','started':time.time()})
        records=[]
        try:
            if meta.get('source_attribute_release'):
                from source_release_preparation import verify_candidates
                rows=verify_candidates(read(task),meta['source_attribute_release'])
            else:
                rows,overlay=apply_overlay(read(task),local_lookup)
                rows=refresh_verified_roles(rows,meta['roles'],semantic_match)
                rows=apply_orientation_overrides(rows,rhg_paths.resolve(read(CODE/'source_orientation_overrides.json')))
                rows,_=plan_candidates(rows,args.pool/'texture_derivatives',config['texture_decoder'])
            entities=[]
            for row in rows:
                try:
                    row=activate_runtime_release(row,args.runtime_material_pairs,config)
                    if material_index.get('rejections'):
                        from prepared_materials import identity as material_identity,fingerprint as material_fingerprint
                        rejected=material_index['rejections'].get(material_fingerprint(material_identity(row)))
                        if rejected:
                            raise ValueError('Independent offline material asset rejection: '+json.dumps(rejected))
                    if row.get('pool_counter_reflection'):
                        row['source_geometry_variant']={
                            'kind':'counter_long_axis_reflection',
                            'source_wrapper_sha256':row['source_component_provenance']['wrapper_sha256'],
                            'matrix':list(row['canonical_transform']),'front_preserved':'+Y',
                            'reason':'offline qualification of the certified reflected counter contract'}
                    role='kitchen_sink' if 'kitchen_sink' in row['catalog_roles'] else next(iter(sorted(set(row['catalog_roles']) & set(meta['roles']))))
                    slot={'entity_id':'pool_'+row['pool_candidate_key'],'role':role,'binding_semantic_key':role,
                          'layout_slot_id':role,'dimensions_m':row['dimensions_m'],'center_xy_m':[0,0],
                          'base_z_m':0,'yaw_deg':0,'contract_yaw_deg':0}
                    entity=preparation_entity(slot,row,1.,row['dimensions_m']);entities.append(entity)
                except Exception as error:
                    records.append({'candidate_key':row['pool_candidate_key'],'asset_id':row['asset_id'],
                                    'status':'source_entry_preparation_failed','error':repr(error)})
            manifest=work/'source_manifest.json';atomic_json(manifest,{'entities':entities})
            geometry=work/'source_geometry_probe.json';support=work/'source_support_probe.json'
            if entities:
                with (work/'geometry.log').open('w') as log:
                    result=subprocess.run([sys.executable,str(CODE/'prepare_sources_resilient.py'),
                        '--manifest',str(manifest),'--out',str(geometry),'--helpers-dir',str(CODE.parent),
                        '--blender',config['blender']],env=env,stdout=log,stderr=subprocess.STDOUT,timeout=1200)
                if result.returncode not in (0,1):raise RuntimeError('geometry worker exit '+str(result.returncode))
                candidates=apply_geometry_probe(entities,read(geometry),signature)
                valid=[e for e in candidates if prepared_candidate(e)]
                atomic_json(work/'support_manifest.json',{'entities':valid})
                if valid:
                    with (work/'support.log').open('w') as log:
                        subprocess.run([config['blender'],'--background','--threads','4','--python-exit-code','1',
                            '--python',str(CODE/'probe_support_contacts.py'),'--','--manifest',str(work/'support_manifest.json'),
                            '--out',str(support),'--geometry-probe',str(geometry),'--helpers-dir',str(CODE.parent)],
                            env=env,stdout=log,stderr=subprocess.STDOUT,timeout=600)
                candidates=apply_records(candidates,read(support) if support.exists() else {'records':[]},
                    blender_version=version,mdl_search_paths=config['mdl_search_paths'],importer_signature=signature,
                    support_signature=support_signature(CODE,signature))
                qualified=[]
                for row in candidates:
                    passed=prepared_candidate(row) and support_geometry_prepared(row)
                    records.append({'candidate_key':row['pool_candidate_key'],'asset_id':row['asset_id'],
                        'status':'prepared' if passed else 'source_or_support_preparation_failed',
                        'error':row.get('probe_rejected') or row.get('source_support_geometry_rejection')})
                    if passed:
                        row.pop('texture_derivative_plan',None)
                        row['catalog_state']='placement_candidate_unprepared' # compatible role query; pool receipt carries qualification
                        qualified.append(row)
                atomic_json(work/'qualified_candidates.json',qualified)
        except Exception as error:
            (work/'exception.txt').write_text(traceback.format_exc())
            known={r['candidate_key'] for r in records}
            records.extend({'candidate_key':r['pool_candidate_key'],'asset_id':r['asset_id'],
                'status':'worker_failure','error':repr(error)} for r in read(task) if r['pool_candidate_key'] not in known)
        atomic_json(work/'receipt.json',{'host':socket.gethostname(),'records':records,'task_sha256':HashMemo().digest(task),
            'blender_version':version,'importer_signature':signature,'completed_at':time.time()})
        print(json.dumps({'task':task.stem,'prepared':sum(r['status']=='prepared' for r in records),'total':len(records)}),flush=True)

def finalize(args):
    from collections import Counter
    from support_contact_cache import item_key,implementation_signature as support_signature
    from prepared_asset_pool import SCHEMA
    meta=read(args.pool/'manifest.json');tasks=sorted((args.pool/'tasks').glob('*.json'))
    assert all((args.pool/'results'/task.stem/'receipt.json').is_file() for task in tasks),'Preparation still running'
    target=args.pool/'prepared_assets.sqlite3'
    assert not target.exists(),'Never overwrite a sealed pool'
    statuses=Counter();qualified=0;signature=None;version=None;rows=[];annotation_identities=set()
    acceptance_index=read(args.material_artifact_index) if args.material_artifact_index else {'artifacts':{}}
    accepted_materials={ref['sha256']:ref for ref in acceptance_index['artifacts'].values()}
    accepted_materials.update({record['artifact']['sha256']:record['artifact']
                              for record in acceptance_index.get('case_artifacts',{}).values()})
    def verify_acceptance(ref):
        memo=HashMemo()
        try:
            certificate=ref['acceptance']
            if memo.digest(certificate['path'])!=certificate['sha256']:
                raise ValueError('Material acceptance certificate changed')
            evidence=read(certificate['path'])
            if evidence.get('passed') is not True or evidence['manifest_sha256']!=ref['sha256']:
                raise ValueError('Material acceptance identity mismatch')
            if any(memo.digest(e['path'])!=e['sha256'] for e in evidence['evidence']):
                raise ValueError('Material acceptance evidence changed')
            return ref['sha256'],None
        except (KeyError,ValueError,OSError) as error:
            return ref['sha256'],str(error)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as verifier:
        acceptance_errors=dict(verifier.map(verify_acceptance,accepted_materials.values()))
    quarantine_path=ROOT/'configs/prepared_asset_quarantine.json'
    quarantine=read(quarantine_path) if quarantine_path.exists() else {'schema':'rhg.native_assembly_quarantine.v1','entries':[]}
    assert quarantine['schema']=='rhg.native_assembly_quarantine.v1'
    quarantined=0
    with sqlite3.connect(target.with_suffix('.tmp')) as db:
        db.execute('CREATE TABLE candidates(candidate_key TEXT PRIMARY KEY, asset_id TEXT, candidate_json TEXT, geometry_json TEXT, support_json TEXT)')
        db.execute('CREATE TABLE quarantined_candidates(candidate_key TEXT PRIMARY KEY, asset_id TEXT, candidate_json TEXT, geometry_json TEXT, support_json TEXT, reason_json TEXT)')
        for task in tasks:
            work=args.pool/'results'/task.stem;receipt=read(work/'receipt.json')
            assert HashMemo().digest(task)==receipt['task_sha256']
            assert {r['pool_candidate_key'] for r in read(task)}=={r['candidate_key'] for r in receipt['records']},'Missing candidate receipts'
            statuses.update(r['status'] for r in receipt['records']);rows.extend(receipt['records'])
            if signature is None:signature=receipt['importer_signature'];version=receipt['blender_version']
            assert signature==receipt['importer_signature'] and version==receipt['blender_version']
            if not (work/'qualified_candidates.json').exists():continue
            prepared_rows=read(work/'qualified_candidates.json')
            if not prepared_rows:continue
            geometry=read(work/'source_geometry_probe.json')['lookup'];support={r['key']:r for r in read(work/'source_support_probe.json')['records']}
            for original in prepared_rows:
                row=copy.deepcopy(original);geo=copy.deepcopy(geometry[row['source_geometry_probe_key']]);sup=support[item_key(row)]
                consumption=row['annotation_dimension_consumption']
                annotation_identities.add((consumption['snapshot_sha256'],consumption['lookup_sha256']))
                if geo.get('prepared_material_artifact') or geo.get('source_material_compatibility',{}).get('translated_materials') or row.get('runtime_release_selection'):
                    prepared=geo.get('prepared_material_artifact',{})
                    if not prepared and row.get('runtime_release_selection'):
                        from prepared_materials import fingerprint as material_fingerprint
                        material_key=material_fingerprint({'source_sha256':row['asset_sha256'],
                            'runtime_sha256':row['runtime_sha256'],'canonical_transform':[float(v) for v in row['canonical_transform']]})
                        prepared=acceptance_index['artifacts'].get(material_key,{})
                    accepted=accepted_materials.get(prepared.get('sha256'))
                    try:
                        if not accepted or accepted['path']!=prepared['path']:
                            raise ValueError('Independent offline material acceptance missing or failed')
                        if acceptance_errors[prepared['sha256']]:
                            raise ValueError(acceptance_errors[prepared['sha256']])
                    except (KeyError,ValueError,OSError) as error:
                        statuses['prepared']-=1;statuses['material_acceptance_failed_or_pending']+=1
                        result=next(r for r in receipt['records'] if r['candidate_key']==row['pool_candidate_key'])
                        result.update(status='material_acceptance_failed_or_pending',source_preparation_status='prepared',error=str(error))
                        continue
                    row['prepared_material_artifact']=copy.deepcopy(accepted)
                    geo['prepared_material_artifact']=copy.deepcopy(accepted)
                    geo['source_material_compatibility']['prepared_material_artifact']=copy.deepcopy(accepted)
                for key in ('mesh_material_records','material_images','upward_planes_m','previews'):geo.pop(key,None)
                if 'measurement' in geo:geo['measurement']={k:v for k,v in geo['measurement'].items() if k in ('visual_footprint_polygon_xy_m','canonical_dimensions_m')}
                for key in ('annotation_overlay','annotation_field_values','source_record_metadata','annotation_hints',
                            'texture_derivative_plan','source_support_geometry'):row.pop(key,None)
                values=(row['pool_candidate_key'],row['asset_id'],json.dumps(row),json.dumps(geo),json.dumps(sup))
                reason=next((e for e in quarantine['entries'] if e['runtime_sha256']==row['runtime_sha256'] and e['blender_version']==version),None)
                if reason:
                    db.execute('INSERT INTO quarantined_candidates VALUES(?,?,?,?,?,?)',(*values,json.dumps(reason)))
                    statuses['prepared']-=1;statuses['assembly_unstable']+=1;quarantined+=1
                    result=next(r for r in receipt['records'] if r['candidate_key']==row['pool_candidate_key'])
                    result.update(status='assembly_unstable',source_preparation_status='prepared',quarantine=reason)
                    continue
                db.execute('INSERT INTO candidates VALUES(?,?,?,?,?)',values)
                qualified+=1
        db.execute('CREATE INDEX asset_lookup ON candidates(asset_id)')
    assert len(annotation_identities)==1,'Mixed annotation inputs in one pool'
    snapshot_sha,lookup_sha=next(iter(annotation_identities));config=read(args.pool/'configuration.json')
    assert snapshot_sha==config['annotation_sha256']
    target.with_suffix('.tmp').replace(target)
    receipt={**meta,'schema':SCHEMA,'sha256':HashMemo().digest(target),'qualified_count':qualified,
        'candidate_status_counts':dict(statuses),'importer_signature':signature,'blender_version':version,
        'support_signature':support_signature(CODE,signature),'finalized_at':time.time(),
        'source_qualified_count_before_quarantine':qualified+quarantined,'assembly_quarantined_count':quarantined,
        'material_acceptance_index_sha256':HashMemo().digest(args.material_artifact_index) if args.material_artifact_index else None,
        'material_acceptance_gate':'independent_offline_asset_acceptance_required_for_translated_materials',
        'quarantine_registry_sha256':HashMemo().digest(quarantine_path) if quarantine_path.exists() else None,
        'annotation_identity':{'snapshot_sha256':snapshot_sha,'lookup_sha256':lookup_sha,
            'delivery_receipt_sha256':config.get('annotation_delivery_receipt_sha256')}}
    atomic_json(target.with_suffix('.receipt.json'),receipt);atomic_json(args.pool/'all_candidate_results.json',rows)
    print(json.dumps(receipt),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['init','worker','finalize'])
    p.add_argument('--pool',type=Path,required=True);p.add_argument('--config',type=Path)
    p.add_argument('--catalog',type=Path);p.add_argument('--lookup',type=Path);p.add_argument('--blender')
    p.add_argument('--gpu',help='Explicit worker GPU; overrides the frozen preparation configuration device only')
    p.add_argument('--runtime-release-manifest',type=Path,help='Explicit available_models.jsonl; derived runtimes are remeasured in a new pool')
    p.add_argument('--allow-material-substitutes',action='store_true',help='Explicitly admit labelled substitutions; never claims original material recovery')
    p.add_argument('--runtime-material-pairs',type=Path,help='Independent source/repaired material-pair results required for changed runtime bytes')
    p.add_argument('--material-artifact-index',type=Path,help='Reuse immutable offline material libraries and their asset acceptance')
    p.add_argument('--role',action='append',help='Repeat to freeze the union of roles required by multiple household cases')
    args=p.parse_args();{'init':initialize,'worker':worker,'finalize':finalize}[args.mode](args)
if __name__=='__main__':main()
