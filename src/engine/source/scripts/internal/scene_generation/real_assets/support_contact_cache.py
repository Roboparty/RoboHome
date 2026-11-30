"""Independent identities for additive, selected-source support measurements."""
import copy
import hashlib
import json
from pathlib import Path

from probe_selected_assets import source_key, unscaled_transform
from source_probe_contract import dependency_hashes_match, DependencyHashMemo
from source_support import support_geometry_prepared, support_mode
from run_fixed_layout_preview import selected_sources_measured


def item_key(entity):
    return source_key(entity,unscaled_transform(entity['canonical_transform'],entity['uniform_scale']))


def qualified_geometry_item(entity, report, importer_signature):
    key = item_key(entity)
    if 'lookup' in report:
        records = report['lookup']
        if not isinstance(records,dict):
            return None
    else:
        if report.get('records_are_summaries') or report.get('schema') not in {
                'real_asset_source_geometry_probe.v1','real_asset_source_geometry_probe.v2'}:
            return None
        records = {record.get('key'):record for record in report.get('records',[])}
    record = records.get(key,{})
    item = dict(entity,source_geometry_probe_key=key,source_dimensions_m=record.get('dimensions_m',[]))
    if not selected_sources_measured([item],{'lookup':records},importer_signature):
        return None
    return item


def implementation_signature(code, importer_signature):
    code = Path(code)
    files = {name:hashlib.sha256((code/name).read_bytes()).hexdigest()
             for name in ('source_support.py','support_contact_cache.py','probe_support_contacts.py')}
    return hashlib.sha256(json.dumps({'importer':importer_signature,'support_code':files},sort_keys=True).encode()).hexdigest()


def record_matches(entity, record, *, blender_version, mdl_search_paths, importer_signature, support_signature, memo=None):
    frame = {name:entity.get(name) for name in ('canonical_front_axis','units','up_axis')}
    roots = [str(Path(path).resolve()) for path in mdl_search_paths]
    return bool(blender_version and record.get('key') == item_key(entity)
                and record.get('blender_version') == blender_version
                and record.get('mdl_search_paths') == roots
                and record.get('probe_implementation_sha256') == importer_signature
                and record.get('support_implementation_sha256') == support_signature
                and record.get('source_frame_contract') == frame
                and dependency_hashes_match(record,memo))


def apply_records(candidates, report, **context):
    records = {record.get('key'):record for record in report.get('records',[])}
    memo = DependencyHashMemo()
    result = []
    for source in candidates:
        candidate = copy.deepcopy(source)
        candidate.pop('source_support_geometry',None)
        candidate.pop('source_support_geometry_rejection',None)
        if not all(candidate.get(name) for name in ('asset_sha256','runtime_sha256','canonical_transform')):
            result.append(candidate)
            continue
        entity = dict(candidate,uniform_scale=1)
        record = records.get(item_key(entity),{})
        if record_matches(entity,record,memo=memo,**context):
            if record.get('passed') and support_geometry_prepared(record):
                candidate['source_support_geometry'] = copy.deepcopy(record['source_support_geometry'])
                candidate['source_visual_footprint_polygon_xy_m'] = copy.deepcopy(record['source_support_geometry']['visual_footprint_polygon_xy_m'])
            elif not record.get('passed'):
                candidate['source_support_geometry_rejection'] = record.get('error') or 'source_support_measurement_failed'
        result.append(candidate)
    return result


def evidence_identity(entities, report):
    records = {record.get('key'):record for record in report.get('records',[])}
    parent_ids = {entity.get('supported_by_entity_id') or entity.get('support_entity_id')
                  for entity in entities if support_mode(entity) == 'surface'}
    identities = {}
    for entity in entities:
        if support_mode(entity) != 'surface' and entity['entity_id'] not in parent_ids:
            continue
        key = item_key(entity)
        record = records.get(key)
        identities[key] = hashlib.sha256(json.dumps(record,sort_keys=True,separators=(',',':')).encode()).hexdigest() if record else None
    return identities


def selected_contacts_measured(entities, report, **context):
    records = {record.get('key'):record for record in report.get('records',[])}
    memo = DependencyHashMemo()
    for entity in entities:
        if support_mode(entity) != 'surface':
            continue
        record = records.get(item_key(entity),{})
        if not record.get('passed') or not support_geometry_prepared(entity) or not record_matches(entity,record,memo=memo,**context):
            return False
    return True
