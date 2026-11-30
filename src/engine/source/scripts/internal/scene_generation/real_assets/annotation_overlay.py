"""Frozen, source-bound annotation reuse without registry status promotion."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import time

SCHEMA = 1
DELIVERY_SCHEMA = 2
DIMENSION_CONSUMER_SCHEMA = 2
IDENTITY_TRANSFORM = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
FIELDS = ('asset_entry','coordinate_transform','dimensions','direction','function','semantic')
DELIVERY_FIELDS = FIELDS+('units_and_up_axis','pivot_and_hierarchy')
_FILE_HASHES = {}
_LOOKUP_VALIDATED = {}
_DIMENSION_CONTEXTS = {}


def _stat(path):
    stat = Path(path).stat()
    return [stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns]


def _hash(path):
    path = Path(path)
    identity = (str(path.resolve()),tuple(_stat(path)))
    # Receipts can be rewritten within one filesystem timestamp tick. Read
    # these small JSON controls afresh while retaining large source caches.
    if path.suffix.lower()=='.json' or identity not in _FILE_HASHES:
        digest = hashlib.sha256()
        with path.open('rb') as handle:
            for block in iter(lambda:handle.read(1024*1024),b''):
                digest.update(block)
        _FILE_HASHES[identity] = digest.hexdigest()
    return _FILE_HASHES[identity]


def _resolved(path):
    return str(Path(path).resolve()) if path else ''


def _normalized(path):
    return os.path.normpath(str(path)) if path else ''


def _receipt(path,expected):
    try:
        record = json.loads(path.read_text())
    except (OSError,ValueError) as exc:
        raise ValueError('annotation verification receipt unavailable: '+str(path)) from exc
    if record.get('verified') is not True or record.get('ledger_sha256') != expected:
        raise ValueError('annotation receipt does not verify pinned snapshot: '+str(path))
    return {'path':str(path),'sha256':_hash(path)}


def _delivery_verification(snapshot, expected, receipt_path, receipt_sha256):
    receipt_path = Path(receipt_path)
    if not receipt_sha256 or len(receipt_sha256) != 64 or _hash(receipt_path) != receipt_sha256:
        raise ValueError('annotation delivery receipt hash mismatch')
    receipt = json.loads(receipt_path.read_text())
    reference = receipt.get('ledger_ref') or {}
    if (receipt.get('verified') is not True or receipt.get('closed') is not True
            or reference.get('sha256') != expected or _resolved(reference.get('path')) != _resolved(snapshot)):
        raise ValueError('annotation delivery does not verify pinned snapshot')
    records = []
    for label, key in (('audit','independent_audit_ref'),('closure','closed_ref')):
        ref = receipt.get(key) or {}
        if not ref.get('path') or not ref.get('sha256') or _hash(ref['path']) != ref['sha256']:
            raise ValueError('annotation '+label+' hash mismatch')
        record = json.loads(Path(ref['path']).read_text())
        if record.get('verified') is not True or record.get('ledger_sha256') != expected:
            raise ValueError('annotation '+label+' does not verify pinned snapshot')
        records.append((record,{'path':str(Path(ref['path']).resolve()),'sha256':ref['sha256']}))
    audit, closed = records[0][0], records[1][0]
    if closed.get('closed') is not True or closed.get('audit_sha256') != records[0][1]['sha256']:
        raise ValueError('annotation closure does not bind verified audit')
    if not all(audit.get(key) is True for key in ('component_only','all_current_children_and_direction9_preserved',
                                                'all_nonfunction_fields_topmetadata_runtime_preserved')):
        raise ValueError('annotation delivery scope preservation evidence missing')
    if any(not isinstance(pair,list) or len(pair) != 2 or pair[1] != 'function'
           for pair in audit.get('changed_field_pairs',[])):
        raise ValueError('annotation delivery scope includes unsupported changes')
    return [item[1] for item in records], {'format':'verified_current_acceptance_v1',
        'path':str(receipt_path.resolve()),'sha256':receipt_sha256,'scope':'component_function_delta_preserves_other_fields'}


def _source_proof(record):
    reference = ((record.get('fields',{}).get('asset_entry') or {}).get('strict_evidence') or {}).get('proof_ref') or (record.get('runtime_import') or {}).get('proof') or {}
    path,expected = reference.get('result_path'),reference.get('result_sha256')
    if not path or not expected:
        return {'verified':False,'reason':'historical_source_hash_missing'}
    try:
        if _hash(path) != expected:
            return {'verified':False,'reason':'historical_proof_hash_mismatch'}
        result = json.loads(Path(path).read_text())
        source = result.get('source_paths') or {}
        if not source.get('asset_sha256') or _resolved(source.get('canonical_path')) != _resolved(record.get('canonical_path')):
            return {'verified':False,'reason':'historical_proof_source_identity_mismatch'}
        return {'verified':True,'proof_path':path,'proof_sha256':expected,'canonical_path':source['canonical_path'],'runtime_path':source.get('runtime_path'),'asset_sha256':source['asset_sha256'],'runtime_sha256':source.get('runtime_sha256')}
    except (OSError,ValueError,TypeError):
        return {'verified':False,'reason':'historical_proof_unavailable'}


def _compact(record, schema=SCHEMA):
    fields = {}
    for name in (DELIVERY_FIELDS if schema == DELIVERY_SCHEMA else FIELDS):
        field = record.get('fields',{}).get(name)
        if not isinstance(field,dict):
            continue
        fields[name] = {key:copy.deepcopy(field[key]) for key in ('status','strict_status','value','verification_scope','coordinate_frame','units','source_hash','producer','provenance') if key in field}
        if schema == DELIVERY_SCHEMA:
            fields[name].update({key:copy.deepcopy(field[key]) for key in ('candidates','components','children','component_id','component_path') if key in field})
        evidence = field.get('strict_evidence')
        if isinstance(evidence,dict):
            fields[name]['strict_evidence'] = {key:copy.deepcopy(evidence[key]) for key in ('status','scope','value','value_m','axis_convention','evidence_method','proof_ref','producer','provenance','source_hash','coordinate_frame','units','unit_evidence','canonical_transform','pose','component_id') if key in evidence}
    return {'asset_id':record['asset_id'],'canonical_path':record.get('canonical_path'),'asset_kind':record.get('asset_kind'),'schema':record.get('schema'),'producer':record.get('producer'),'provenance':record.get('provenance'),'fields':fields,'source_proof':_source_proof(record)}


def prepare_snapshot(snapshot_path,cache_dir,expected_sha256,*,delivery_receipt=None,expected_delivery_sha256=None):
    started = time.monotonic()
    snapshot,cache = Path(snapshot_path),Path(cache_dir)
    if len(expected_sha256) != 64:
        raise ValueError('expected annotation SHA256 is required')
    cache.mkdir(parents=True,exist_ok=True)
    schema = DELIVERY_SCHEMA if delivery_receipt else SCHEMA
    if delivery_receipt:
        receipts,delivery = _delivery_verification(snapshot,expected_sha256,delivery_receipt,expected_delivery_sha256)
    else:
        if expected_delivery_sha256:
            raise ValueError('annotation delivery receipt path is required')
        receipts = [_receipt(snapshot.parent/name,expected_sha256) for name in ('independent_verification.json','scope_boundary_verification.json')]
        delivery = None
    lookup = cache/('annotation_'+expected_sha256+'_v'+str(schema)+'.sqlite3')
    report_path = Path(str(lookup)+'.json')
    identity = {'snapshot_path':str(snapshot.resolve()),'snapshot_stat':_stat(snapshot),'snapshot_sha256':expected_sha256,'overlay_schema':schema,'receipts':receipts}
    if delivery:
        identity['delivery'] = delivery
    if lookup.is_file() and report_path.is_file():
        report = json.loads(report_path.read_text())
        if report.get('identity') == identity and report.get('lookup_sha256') == _hash(lookup):
            return lookup,dict(report,cache_hit=True,dimension_consumer_schema=DIMENSION_CONSUMER_SCHEMA,
                               dimension_upgrade='bounded_matching_proof_hydration_no_ledger_reparse',elapsed_s=round(time.monotonic()-started,3))
    fd,temp = tempfile.mkstemp(prefix='annotation_',suffix='.sqlite3',dir=cache)
    os.close(fd)
    connection = sqlite3.connect(temp)
    count,proof_count = 0,0
    digest = hashlib.sha256()
    stream_started = time.monotonic()
    try:
        connection.execute('CREATE TABLE annotations (asset_id TEXT PRIMARY KEY, canonical_path TEXT NOT NULL, record_json TEXT NOT NULL)')
        connection.execute('CREATE INDEX source_alias ON annotations(canonical_path)')
        with snapshot.open('rb') as handle:
            for line in handle:
                digest.update(line)
                if not line.strip():
                    continue
                record = _compact(json.loads(line),schema)
                # Canonical absolute ledger paths are normalized strings. Resolve
                # filesystem aliases only for the handful of consumed/proven sources.
                connection.execute('INSERT INTO annotations VALUES (?,?,?)',(record['asset_id'],_normalized(record.get('canonical_path')),json.dumps(record,separators=(',',':'))))
                count += 1
                proof_count += int(record['source_proof']['verified'])
        if digest.hexdigest() != expected_sha256 or _stat(snapshot) != identity['snapshot_stat']:
            raise ValueError('annotation snapshot hash mismatch or changed during preparation')
        connection.execute('CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT)')
        connection.execute('INSERT INTO metadata VALUES (?,?)',('identity',json.dumps(identity)))
        connection.commit()
        connection.close()
        os.replace(temp,lookup)
        report = {'identity':identity,'lookup_path':str(lookup),'lookup_sha256':_hash(lookup),'record_count':count,'historical_source_proof_count':proof_count,'cache_hit':False,'formal_registry_modified':False,'cold_stream_s':round(time.monotonic()-stream_started,3),'elapsed_s':round(time.monotonic()-started,3)}
        fd,report_temp = tempfile.mkstemp(prefix='annotation_report_',dir=cache)
        with os.fdopen(fd,'w') as handle:
            json.dump(report,handle,indent=2)
        os.replace(report_temp,report_path)
        return lookup,report
    finally:
        connection.close()
        if os.path.exists(temp):
            os.unlink(temp)


def _validate_lookup(lookup):
    identity = (str(lookup.resolve()),tuple(_stat(lookup)))
    if identity not in _LOOKUP_VALIDATED:
        report = json.loads(Path(str(lookup)+'.json').read_text())
        if report.get('identity',{}).get('overlay_schema') not in (SCHEMA,DELIVERY_SCHEMA) or report.get('lookup_sha256') != _hash(lookup):
            raise ValueError('annotation lookup integrity mismatch')
        _LOOKUP_VALIDATED[identity] = report
    return _LOOKUP_VALIDATED[identity]


def _source_matches(candidate,record):
    proof = record['source_proof']
    if not proof.get('verified'):
        return False,proof.get('reason','historical_source_hash_missing')
    if _resolved(candidate.get('canonical_path')) != _resolved(proof.get('canonical_path')):
        return False,'source_path_mismatch'
    try:
        if _hash(candidate['canonical_path']) != proof['asset_sha256']:
            return False,'source_hash_mismatch'
        runtime = candidate.get('runtime_path') or candidate['canonical_path']
        if _resolved(runtime) != _resolved(proof.get('runtime_path') or proof['canonical_path']):
            return False,'runtime_derivative_mapping_missing'
        runtime_expected = proof.get('runtime_sha256') or proof['asset_sha256']
        if _hash(runtime) != runtime_expected:
            return False,'runtime_hash_mismatch'
    except OSError:
        return False,'source_unavailable'
    return True,'source_hash_verified'


def _field_scope(field,candidate):
    evidence = field.get('strict_evidence') or {}
    scope = str(evidence.get('scope') or field.get('verification_scope') or '').lower()
    if 'component' in scope:
        component = evidence.get('component_id') or field.get('component_id')
        if not component or component != candidate.get('annotation_component_scope'):
            return False
    if candidate.get('source_component_provenance') and 'component' not in scope:
        return False
    return True


def _role_contract(fields, candidate, source_verified):
    aliases = {'kitchen_wall_cabinet':'upper_cabinet','kitchen_upper_cabinet':'upper_cabinet','wall_cabinet':'upper_cabinet',
               'kitchen_base_cabinet':'kitchen_counter','base_cabinet':'kitchen_counter','floor_cabinet':'kitchen_counter',
               'nightstand':'side_table','bedside_table':'side_table','tea_table':'coffee_table','couch':'sofa',
               'dressing_table':'vanity','bookshelf':'bookcase','tv':'television'}
    known = {'upper_cabinet','kitchen_counter','side_table','coffee_table','dining_table','dining_chair','armchair',
             'bed','sofa','wardrobe','vanity','desk','bookcase','television','mirror','lamp','rug','sink','kitchen_sink',
             'shower','toilet','cooktop','vase','bottle','book','cup','plate','bowl'}
    roles = {}
    for name in ('semantic','function'):
        field = fields.get(name) or {}
        if not source_verified or field.get('status') != 'confirmed' or field.get('strict_status') != 'confirmed' or not _field_scope(field,candidate):
            continue
        if (field.get('strict_evidence') or {}).get('status') not in (None,'confirmed'):
            continue
        value = field.get('value') or {}
        if not isinstance(value,dict):
            continue
        raw = [value.get(key) for key in ('canonical_role','primary_role','fine_type')] if name == 'semantic' else value.get('functional_slots') or []
        if not isinstance(raw,list):
            continue
        normalized = {aliases.get(str(role).strip().lower().replace(' ','_'),str(role).strip().lower().replace(' ','_')) for role in raw if isinstance(role,str)}
        if normalized & known:
            roles[name] = normalized & known
    conflict = len(roles) == 2 and not (roles['semantic'] & roles['function'])
    effective = set.intersection(*roles.values()) if roles else set()
    return {'schema':'rhg.annotation_role_contract.v1','source_version_verified':source_verified,
            'roles':sorted(effective),'conflict':conflict,'fields':{key:sorted(value) for key,value in roles.items()},
            'component_id':candidate.get('annotation_component_scope'),'physical_affordances_verified':False}


def prepare_dimension_cache(lookup_path):
    lookup=Path(lookup_path)
    metadata=_validate_lookup(lookup)
    path=lookup.with_name(lookup.stem+'_dimensions_v'+str(DIMENSION_CONSUMER_SCHEMA)+'.sqlite3')
    identity={'lookup_sha256':metadata['lookup_sha256'],'consumer_schema':DIMENSION_CONSUMER_SCHEMA,
              'consumer_code_sha256':_hash(__file__)}
    connection=sqlite3.connect(path)
    try:
        connection.execute('CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY,value TEXT NOT NULL)')
        connection.execute('CREATE TABLE IF NOT EXISTS contexts (identity TEXT PRIMARY KEY,context_json TEXT NOT NULL,context_sha256 TEXT NOT NULL)')
        row=connection.execute("SELECT value FROM metadata WHERE key='identity'").fetchone()
        cache_hit=bool(row and json.loads(row[0])==identity)
        if not cache_hit:
            connection.execute('DELETE FROM contexts')
            connection.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)',('identity',json.dumps(identity,sort_keys=True)))
            connection.commit()
    finally:
        connection.close()
    return path,{'dimension_consumer_schema':DIMENSION_CONSUMER_SCHEMA,'cache_hit':cache_hit,
                 'snapshot_reparsed':False,'source_lookup_modified':False,'path':str(path),'lookup_sha256':metadata['lookup_sha256']}


def _cached_dimension_context(record, cache_path):
    proof=record.get('source_proof') or {}
    path=proof.get('proof_path')
    identity={'record_sha256':hashlib.sha256(json.dumps(record,sort_keys=True).encode()).hexdigest()}
    for label,location in (('proof',path),('source',proof.get('canonical_path'))):
        try:
            identity[label+'_stat']=_stat(location) if location else None
        except OSError:
            identity[label+'_stat']=None
    key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    connection=sqlite3.connect(cache_path)
    try:
        row=connection.execute('SELECT context_json,context_sha256 FROM contexts WHERE identity=?',(key,)).fetchone()
        if row and hashlib.sha256(row[0].encode()).hexdigest()==row[1]:
            return json.loads(row[0])
        context=_dimension_context(record)
        payload=json.dumps(context,sort_keys=True,separators=(',',':'))
        connection.execute('INSERT OR REPLACE INTO contexts VALUES (?,?,?)',(key,payload,hashlib.sha256(payload.encode()).hexdigest()))
        connection.commit()
        return context
    finally:
        connection.close()


def _dimension_context(record):
    """Hydrate only matched hash-bound pilot proofs, retaining v1 lookup compatibility."""
    proof = record.get('source_proof') or {}
    path, expected = proof.get('proof_path'), proof.get('proof_sha256')
    if not proof.get('verified') or not path or not expected:
        return {}
    try:
        key = (path, expected, tuple(_stat(path)))
        if key in _DIMENSION_CONTEXTS:
            return _DIMENSION_CONTEXTS[key]
        if _hash(path) != expected:
            return {}
        source = json.loads(Path(path).read_text())
        context = {}
        entities = source.get('entities') or []
        if entities:
            context['canonical_transform'] = entities[0].get('prepared_input', {}).get('canonical_transform')
        inventory = (source.get('source_baseline') or {}).get('source_inventory') or []
        static = inventory and all(not item.get('animation_data_present') and not item.get('data_animation_present')
                                   and not item.get('shape_keys') and not item.get('constraints') and not item.get('modifiers')
                                   for item in inventory)
        if static and (source.get('render_geometry_inspection') or {}).get('render_geometry_complete'):
            context['pose'] = {'kind':'authored_default','frame':1}
            context['pose_inventory_sha256'] = hashlib.sha256(json.dumps(inventory, sort_keys=True).encode()).hexdigest()
            context['scope'] = 'whole_object'
        for owner in (source, source.get('source_baseline') or {}):
            if isinstance(owner.get('unit_evidence'),dict):
                context['unit_evidence'] = owner['unit_evidence']
        # Authored USD metric scale and axis are valid source-bound unit evidence.
        try:
            from pxr import Usd, UsdGeom
            stage = Usd.Stage.Open(proof['canonical_path'])
            if stage and stage.HasAuthoredMetadata('metersPerUnit') and stage.HasAuthoredMetadata('upAxis'):
                context['unit_evidence'] = {'verified':True,'unit':'m','method':'authored_meters_per_unit',
                    'meters_per_unit':UsdGeom.GetStageMetersPerUnit(stage),'up_axis':str(UsdGeom.GetStageUpAxis(stage)),
                    'source_sha256':proof['asset_sha256']}
        except (ImportError, RuntimeError, ValueError):
            pass
        _DIMENSION_CONTEXTS[key] = context
        return context
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def dimension_decision(candidate, record, source_verified, context=None):
    field = (record.get('fields') or {}).get('dimensions') or {}
    value, evidence = field.get('value') or {}, field.get('strict_evidence') or {}
    proof = record.get('source_proof') or {}
    context = context or {}
    receipt = {'consumer_schema':DIMENSION_CONSUMER_SCHEMA,'candidate_asset_id':candidate.get('asset_id'),
        'annotation_asset_id':record.get('asset_id'),'original_dimensions_m':copy.deepcopy(candidate.get('metadata_source_dimensions_m') or candidate.get('dimensions_m')),
        'annotated_dimensions_m':copy.deepcopy(value.get('dimensions_m')),'annotated_status':field.get('status'),
        'annotated_strict_status':field.get('strict_status'),'annotated_evidence_status':evidence.get('status'),
        'annotated_frame':value.get('measurement_frame') or evidence.get('axis_convention'),
        'annotated_units':value.get('unit') or field.get('units'),'source_version_verified':source_verified,
        'source_identity':{'canonical_path':candidate.get('canonical_path'),'runtime_path':candidate.get('runtime_path') or candidate.get('canonical_path'),
                           'asset_sha256':proof.get('asset_sha256'),'runtime_sha256':proof.get('runtime_sha256'),
                           'derivative_mapping':copy.deepcopy(candidate.get('annotation_derivative_mapping'))},
        'effective_dimensions_m':copy.deepcopy(candidate.get('dimensions_m')),'effective_authority':'source_metadata',
        'action':'reject','reason':'dimension_field_missing','comparable':False,'conflict':False,'preparation_avoided':False}
    if not field:
        return receipt
    statuses = [str(field.get('status','')).lower(),str(field.get('strict_status','')).lower(),str(evidence.get('status','')).lower()]
    if any(any(token in status for token in ('blocked','conflict','rejected')) for status in statuses):
        receipt['reason'] = 'blocked_or_conflicting'; return receipt
    if not source_verified:
        receipt['reason'] = 'source_identity_unverified'; return receipt
    if not _field_scope(field,candidate):
        receipt['reason'] = 'component_scope_mismatch'; return receipt
    dims = value.get('dimensions_m')
    if not isinstance(dims,list) or len(dims)!=3 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or v<=0 for v in dims):
        receipt['reason'] = 'invalid_dimension_values'; return receipt
    if receipt['annotated_units'] != 'm':
        receipt['reason'] = 'unit_mismatch'; return receipt
    frame = receipt['annotated_frame']
    if frame not in ('canonical_X_Y_Z_extents','right_handed_Z_up_X_preserved'):
        receipt['reason'] = 'frame_mismatch'; return receipt
    transform_field = (record.get('fields') or {}).get('coordinate_transform') or {}
    transform_value = transform_field.get('value') or {}
    transform = evidence.get('canonical_transform') or context.get('canonical_transform') or transform_value.get('source_to_canonical') or transform_value.get('source_to_offline_canonical')
    actual_transform = candidate.get('canonical_transform') or IDENTITY_TRANSFORM
    if transform is None:
        receipt['reason'] = 'canonical_transform_missing'; return receipt
    if len(transform)!=16 or len(actual_transform)!=16 or any(abs(float(a)-float(b))>1e-7 for a,b in zip(transform,actual_transform)):
        receipt['reason'] = 'canonical_transform_mismatch'; return receipt
    receipt['canonical_transform'] = copy.deepcopy(transform)
    confirmed = statuses[0]=='confirmed' and (statuses[1]=='confirmed' or statuses[2]=='confirmed')
    if not confirmed:
        receipt.update(action='hint',reason='unconfirmed_dimension_shortlist_only',effective_authority='source_metadata')
        return receipt
    if frame != 'canonical_X_Y_Z_extents':
        receipt.update(action='hint',reason='canonical_frame_unverified'); return receipt
    unit = evidence.get('unit_evidence') or context.get('unit_evidence') or {}
    if (unit.get('verified') is not True or unit.get('unit')!='m' or not unit.get('method')
            or isinstance(unit.get('meters_per_unit'),bool)
            or not isinstance(unit.get('meters_per_unit'),(int,float)) or not math.isfinite(unit['meters_per_unit']) or unit['meters_per_unit']<=0
            or unit.get('source_sha256',proof.get('asset_sha256'))!=proof.get('asset_sha256')):
        receipt.update(action='hint',reason='unit_evidence_missing'); return receipt
    receipt['unit_evidence']=copy.deepcopy(unit)
    scope = evidence.get('scope') or context.get('scope') or field.get('verification_scope')
    if scope not in ('whole_object','whole_source_geometry','component_only'):
        receipt.update(action='hint',reason='geometry_scope_unverified'); return receipt
    if scope=='component_only' and evidence.get('component_id')!=candidate.get('annotation_component_scope'):
        receipt['reason']='component_scope_mismatch'; return receipt
    pose = evidence.get('pose') or context.get('pose')
    candidate_pose = candidate.get('geometry_pose') or {'kind':'authored_default','frame':1}
    if pose is None:
        receipt.update(action='hint',reason='pose_evidence_missing'); return receipt
    if pose != candidate_pose:
        receipt['reason']='pose_mismatch'; return receipt
    receipt.update(action='reuse',reason='confirmed_source_frame_unit_scope_pose_match',comparable=True,
                   geometry_pose=copy.deepcopy(pose),effective_dimensions_m=copy.deepcopy(dims),effective_authority='confirmed_annotation_for_proposal')
    return receipt


def reconcile_geometry_dimensions(candidate, probe_record):
    candidate=copy.deepcopy(candidate)
    receipt=candidate.get('annotation_dimension_consumption')
    if not receipt or not probe_record.get('passed'):
        return candidate
    proof=(candidate.get('annotation_overlay') or {}).get('source_proof') or {}
    matching = (probe_record.get('asset_sha256')==proof.get('asset_sha256')
                and probe_record.get('runtime_sha256')==proof.get('runtime_sha256')
                and _resolved(probe_record.get('canonical_path'))==_resolved(candidate.get('canonical_path'))
                and _resolved(probe_record.get('runtime_path'))==_resolved(candidate.get('runtime_path') or candidate.get('canonical_path'))
                and probe_record.get('canonical_transform')==receipt.get('canonical_transform')
                and (probe_record.get('geometry_pose') or {'kind':'authored_default','frame':1})==receipt.get('geometry_pose'))
    # Final source identity is independent of historical annotation certification.
    receipt.setdefault('historical_annotation_source_identity',copy.deepcopy(receipt.get('source_identity')))
    receipt['source_identity']={
        'identity_authority':'current_validated_geometry_probe',
        'canonical_path':probe_record.get('canonical_path'),
        'runtime_path':probe_record.get('runtime_path'),
        'asset_sha256':probe_record.get('asset_sha256'),
        'runtime_sha256':probe_record.get('runtime_sha256'),
        'canonical_transform':copy.deepcopy(probe_record.get('canonical_transform')),
        'source_frame_contract':copy.deepcopy(probe_record.get('source_frame_contract')),
        'source_dependency_sha256':copy.deepcopy(probe_record.get('source_dependency_sha256')),
        'derivative_mapping':copy.deepcopy(candidate.get('annotation_derivative_mapping'))}
    receipt['effective_dimensions_m']=copy.deepcopy(probe_record['dimensions_m'])
    receipt['effective_authority']='current_source_geometry_probe'
    receipt['geometry_probe_key']=probe_record.get('key')
    candidate['dimensions_m']=copy.deepcopy(probe_record['dimensions_m'])
    if matching and receipt.get('comparable'):
        errors=[abs(a-b) for a,b in zip(receipt['annotated_dimensions_m'],probe_record['dimensions_m'])]
        receipt['annotation_probe_error_m']=errors
        if any(error>max(.003,.01*abs(value)) for error,value in zip(errors,probe_record['dimensions_m'])):
            receipt.update(conflict=True,resolution='probe_retained_annotation_excluded_from_final_fit')
            candidate['annotation_dimension_conflict']=copy.deepcopy(receipt)
        else:
            receipt['resolution']='current_probe_agrees_with_confirmed_annotation'
    else:
        receipt['resolution']='not_comparable_identity_frame_or_pose'
    return candidate


def dimension_consumption_report(selected_candidates, overlay_report):
    rows=[copy.deepcopy(item['annotation_dimension_consumption']) for item in selected_candidates if item.get('annotation_dimension_consumption')]
    return {'consumer_schema':DIMENSION_CONSUMER_SCHEMA,'snapshot_sha256':overlay_report.get('snapshot_sha256'),
        'lookup_sha256':overlay_report.get('lookup_sha256'),'selected_asset_count':len(selected_candidates),
        'selected_direct_reuse_count':sum(row['action']=='reuse' and not row.get('conflict') for row in rows),
        'selected_hint_count':sum(row['action']=='hint' for row in rows),'selected_rejected_count':sum(row['action']=='reject' for row in rows),
        'selected_conflict_count':sum(bool(row.get('conflict')) for row in rows),'preparation_avoided_count':0,
        'preparation_avoidance_reason':'dimension_reuse_does_not_replace_geometry_material_import_gate','records':rows}


def apply_overlay(candidates,lookup_path):
    lookup = Path(lookup_path)
    metadata = _validate_lookup(lookup)
    dimension_cache, dimension_cache_report = prepare_dimension_cache(lookup)
    report = {'snapshot_sha256':metadata['identity']['snapshot_sha256'],'lookup_sha256':metadata['lookup_sha256'],'candidate_count':len(candidates),'matched_assets':0,'missing_assets':0,'matched_ids':[],'reused_fields':{},'hint_fields':{},'excluded_fields':{},'source_mismatch_count':0,'formal_acceptance_promoted':False}
    report['dimension_cache'] = dimension_cache_report
    report.update(role_matching_count=0,role_conflict_count=0,role_reference_count=0,preparation_avoided_count=0)
    connection = sqlite3.connect(lookup.resolve().as_uri()+'?mode=ro',uri=True)
    result = []
    try:
        for original in candidates:
            candidate = copy.deepcopy(original)
            row = connection.execute('SELECT record_json FROM annotations WHERE asset_id=?',(str(candidate.get('asset_id')),)).fetchone()
            match_kind = 'exact_asset_id'
            if row is None:
                literal_path = _normalized(candidate.get('canonical_path'))
                rows = connection.execute('SELECT record_json FROM annotations WHERE canonical_path=?',(literal_path,)).fetchall()
                if not rows:
                    rows = connection.execute('SELECT record_json FROM annotations WHERE canonical_path=?',(_resolved(candidate.get('canonical_path')),)).fetchall()
                row = rows[0] if len(rows) == 1 else None
                match_kind = 'exact_resolved_source_path_alias'
            if row is None:
                report['missing_assets'] += 1
                receipt=dimension_decision(candidate,{},False)
                receipt.update(reason='annotation_not_found',snapshot_sha256=report['snapshot_sha256'],lookup_sha256=report['lookup_sha256'],match_kind=None)
                candidate['annotation_dimension_consumption']=receipt
                result.append(candidate)
                continue
            record = json.loads(row[0])
            report['matched_assets'] += 1
            report['matched_ids'].append({'candidate_asset_id':candidate['asset_id'],'annotation_asset_id':record['asset_id'],'match_kind':match_kind})
            verified,reason = _source_matches(candidate,record)
            report['source_mismatch_count'] += int(not verified)
            overlay = {'annotation_asset_id':record['asset_id'],'snapshot_sha256':report['snapshot_sha256'],'source_version_verified':verified,'source_version_reason':reason,'source_proof':record['source_proof'],'producer':record.get('producer'),'provenance':record.get('provenance'),'fields':record['fields'],'hints':{},'reused_fields':[],'excluded_fields':{}}
            dimension=dimension_decision(candidate,record,verified,_cached_dimension_context(record,dimension_cache))
            dimension.update(snapshot_sha256=report['snapshot_sha256'],lookup_sha256=report['lookup_sha256'],match_kind=match_kind)
            candidate['annotation_dimension_consumption']=dimension
            for name,field in record['fields'].items():
                statuses = (str(field.get('status','')).lower(),str(field.get('strict_status','')).lower())
                blocked = any(any(word in status for word in ('blocked','conflict','rejected')) for status in statuses)
                scope_valid = _field_scope(field,candidate)
                if blocked or not scope_valid:
                    excluded = 'blocked_or_conflicting' if blocked else 'component_scope_mismatch'
                    overlay['excluded_fields'][name] = excluded
                    report['excluded_fields'][excluded] = report['excluded_fields'].get(excluded,0)+1
                    continue
                confirmed = (verified and statuses[0] == 'confirmed' and statuses[1] == 'confirmed'
                             and (field.get('strict_evidence') or {}).get('status') in (None,'confirmed'))
                value = field.get('value') or {}
                reused = False
                if name == 'dimensions':
                    if dimension['action']=='reuse':
                        candidate.setdefault('metadata_source_dimensions_m',copy.deepcopy(candidate['dimensions_m']))
                        candidate['dimensions_m'] = list(dimension['annotated_dimensions_m'])
                        candidate['annotation_dimensions_evidence'] = copy.deepcopy(field)
                        reused = True
                    elif dimension['action']=='reject':
                        overlay['excluded_fields'][name]=dimension['reason']
                        report['excluded_fields'][dimension['reason']]=report['excluded_fields'].get(dimension['reason'],0)+1
                        continue
                elif confirmed and name == 'function' and isinstance(value,dict):
                    candidate['annotation_function_tags'] = copy.deepcopy(value.get('function_tags') or [])
                    candidate['annotation_function_evidence'] = copy.deepcopy(field)
                    reused = True
                elif confirmed and name == 'direction' and isinstance(value,dict):
                    axis = value.get('functional_front_axis') or value.get('front_axis')
                    frame = value.get('axis_frame')
                    if frame in ('canonical','canonical_frame','canonical_X_Y_Z_extents') and axis in ('+X','-X','+Y','-Y'):
                        candidate['canonical_front_axis'] = axis
                        candidate['annotation_direction_evidence'] = copy.deepcopy(field)
                        reused = True
                if reused:
                    overlay['reused_fields'].append(name)
                    report['reused_fields'][name] = report['reused_fields'].get(name,0)+1
                elif name not in ('asset_entry','coordinate_transform'):
                    overlay['hints'][name] = copy.deepcopy(field)
                    report['hint_fields'][name] = report['hint_fields'].get(name,0)+1
            candidate['annotation_overlay'] = overlay
            contract = _role_contract(record['fields'],candidate,verified)
            contract.update(snapshot_sha256=report['snapshot_sha256'],annotation_asset_id=record['asset_id'])
            candidate['annotation_role_contract'] = contract
            report['role_matching_count'] += int(bool(contract['roles']))
            report['role_conflict_count'] += int(contract['conflict'])
            report['role_reference_count'] += int(bool(set(overlay['hints']) & {'semantic','function'}))
            result.append(candidate)
    finally:
        connection.close()
    return result,report


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--snapshot',type=Path,required=True)
    parser.add_argument('--cache-dir',type=Path,required=True)
    parser.add_argument('--expected-sha256',required=True)
    args = parser.parse_args()
    lookup,report = prepare_snapshot(args.snapshot,args.cache_dir,args.expected_sha256)
    print(json.dumps(report,indent=2))
