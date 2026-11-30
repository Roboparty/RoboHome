"""Default-scene native-articulation selection and portable acceptance."""
import hashlib
import json
from pathlib import Path
import sqlite3


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()


def catalog_path(library, explicit=None):
    if explicit:return Path(explicit).resolve()
    pointer=Path(library)/'registry/native_articulations.json'
    if not pointer.is_file():pointer=Path.home()/'.config/rhg/native_articulations.json'
    if not pointer.is_file():return None
    ref=json.loads(pointer.read_text());path=Path(ref['catalog']).resolve()
    if sha(path)!=ref['sha256']:raise ValueError('Registered native catalog changed')
    return path


def select(manifest, library, catalog=None, policy='reuse_native'):
    catalogue=json.loads(Path(catalog).read_text()) if catalog else None
    by_id={r['asset_id']:r for r in catalogue['records']} if catalogue else {}
    registry=Path(library)/'registry/asset_index.sqlite3';known={}
    if registry.is_file():
        with sqlite3.connect(registry.resolve().as_uri()+'?mode=ro',uri=True) as db:
            for e in manifest['entities']:
                row=db.execute('SELECT record_json FROM assets WHERE asset_id=?',(e['asset_id'],)).fetchone()
                if row:known[e['asset_id']]=json.loads(row[0])
    entries=[];coverage=[];errors=[]
    for e in manifest['entities']:
        record=by_id.get(e['asset_id']);source=known.get(e['asset_id'],{})
        runtime=source.get('runtime_compatibility') or {}
        declared=runtime.get('articulation',False) or any(t!='PhysicsFixedJoint' for t in (runtime.get('joint_summary') or {}).get('joint_types',[]))
        row={'entity_id':e['entity_id'],'asset_id':e['asset_id'],'source_sha256':e['asset_sha256']}
        if policy=='disabled':row['status']='disabled_control'
        elif record and record.get('status')=='static_no_native_joints' and record['source_sha256']==e['asset_sha256']:
            p=(Path(catalog).parent/record['bundle']/'receipt.json').resolve()
            if not p.is_relative_to(Path(catalog).parent.resolve()) or sha(p)!=record['receipt_sha256']:
                raise ValueError('Static native-source inspection changed')
            inspection=json.loads(p.read_text())
            if any(j.get('enabled') and j['type']!='PhysicsFixedJoint' for j in inspection['joints']):
                row['status']='unsupported_native_joint_requires_review';errors.append(row)
            else:row['status']='source_inspected_static'
        elif record:
            if not record.get('joint_motion_qualified') or record['source_sha256']!=e['asset_sha256']:
                row['status']='native_receipt_missing_failed_or_stale';errors.append(row)
            else:
                row.update(status='native_selected',joint_count=record['movable_joint_count'])
                entries.append({'entity':e,'catalog_record':record})
        elif declared:
            row['status']='declared_native_missing_prepared_catalog';errors.append(row)
        elif Path(e['canonical_path']).suffix.lower() in ('.usd','.usda','.usdc','.usdz'):
            # Only accept a static classification bound to the registered bytes.
            identity=next((f.get('md5') for f in source.get('files',[]) if
                           Path(f.get('relative_path','')).name==Path(e['canonical_path']).name),None)
            digest=hashlib.md5(Path(e['canonical_path']).read_bytes()).hexdigest() if identity else None
            if (identity and digest==identity and runtime.get('articulation') is False
                    and (runtime.get('joint_summary') or {}).get('joint_count')==0):
                row['status']='registered_static_usd'
            else:row['status']='usd_requires_offline_joint_inspection';errors.append(row)
        else:row['status']='static_mesh_asset'
        coverage.append(row)
    return {'policy':policy,'entries':entries,'coverage':coverage,'errors':errors,
            'entity_denominator':len(manifest['entities']),'native_entity_denominator':len(entries),
            'native_joint_denominator':sum(e['catalog_record']['movable_joint_count'] for e in entries)}


def validate(scene):
    scene=Path(scene);path=scene/'native_articulation_verification.json'
    if not path.is_file():return {'passed':False,'failures':['native_receipt_missing']}
    r=json.loads(path.read_text());m=json.loads((scene/'composition_manifest.runtime.json').read_text());errors=[]
    if not r.get('passed') or r.get('schema')!='rhg.scene_native_gate.v1':errors.append('native_gate_failed')
    if r.get('manifest_sha256')!=sha(scene/'composition_manifest.runtime.json'):errors.append('native_manifest_changed')
    if r.get('blend_sha256')!=sha(scene/(m['scene_id']+'.blend')):errors.append('native_blend_changed')
    if {e['entity_id'] for e in r.get('coverage',[])}!={e['entity_id'] for e in m['entities']}:errors.append('native_entity_coverage_changed')
    for name,digest in r.get('evidence_sha256',{}).items():
        p=(scene/name).resolve()
        if not p.is_relative_to(scene.resolve()) or not p.is_file() or sha(p)!=digest:errors.append('native_evidence_changed:'+name)
    expected=sum(c.get('joint_count',0) for c in r.get('coverage',[]) if c.get('status')=='native_selected')
    if expected!=r.get('native_joint_denominator'):errors.append('native_joint_denominator_changed')
    reports=r.get('physical_reports',[])
    joint_total=0
    if expected and r.get('active_runtime') not in r.get('evidence_sha256',{}):errors.append('native_runtime_unbound')
    if len(reports)!=r.get('native_entity_denominator'):errors.append('native_physical_reports_missing')
    for ref in reports:
        p=(scene/ref).resolve()
        if not p.is_relative_to(scene.resolve()) or str(p.relative_to(scene.resolve())) not in r.get('evidence_sha256',{}):
            errors.append('native_report_unbound');continue
        if not p.is_file():continue
        physical=json.loads(p.read_text())
        joint_total+=physical.get('joint_denominator',0)
        if physical.get('context_scene_sha256')!=r.get('evidence_sha256',{}).get(r.get('active_runtime')):
            errors.append('native_context_stage_changed')
        if not physical.get('passed') or physical.get('negative_control') or physical.get('elapsed_simulation_s',0)<59 or physical.get('cycles')!=2 or not physical.get('saved_stage_reopened'):
            errors.append('native_motion_incomplete')
        if ('phase_seconds' in physical and physical.get('elapsed_simulation_s',0) <
                len(physical.get('phases',[]))*physical['phase_seconds']-.01):
            errors.append('native_declared_phase_duration_incomplete')
    if joint_total!=expected:
        errors.append('native_physical_joint_coverage_changed')
    return {'passed':not errors,'failures':errors,'native_joint_denominator':expected}
