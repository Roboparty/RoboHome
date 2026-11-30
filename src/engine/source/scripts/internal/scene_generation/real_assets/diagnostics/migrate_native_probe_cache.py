"""Explicitly retain native graph measurements after a reviewed MDL-only change."""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import time

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE))
from source_probe_contract import DependencyHashMemo, dependency_hashes_match, implementation_signature, preparation_signatures
from probe_selected_assets import cached_materials_valid
from stage_checkpoint import atomic_json


def migrate(cache,old_code,old_helpers,new_code,new_helpers):
    cache = Path(cache)
    old_scope = preparation_signatures(old_code,old_helpers)['native_importer_graph']
    new_scope = preparation_signatures(new_code,new_helpers)['native_importer_graph']
    if old_scope != new_scope:
        raise ValueError('Native geometry/import/graph producer changed; migration refused')
    spec = importlib.util.spec_from_file_location('reviewed_legacy_source_contract',Path(old_code)/'source_probe_contract.py')
    legacy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy)
    old_full = legacy.implementation_signature(old_code,old_helpers)
    new_full = implementation_signature(new_code,new_helpers)
    payload = json.loads(cache.read_text())
    if payload.get('probe_implementation_sha256') != old_full:
        raise ValueError('Old cache implementation does not match the reviewed code')
    memo = DependencyHashMemo()
    before = memo.digest(cache)
    migrated,skipped = [],[]
    old_converter = memo.digest(Path(old_code)/'usd_material_compat.py')
    for key,record in payload.get('lookup',{}).items():
        compatibility = record.get('source_material_compatibility',{})
        reason = None
        if not record.get('passed') or compatibility.get('translated_materials'):
            reason = 'failed_or_mdl_translated_record_requires_current_preparation'
        elif record.get('probe_implementation_sha256') != old_full or compatibility.get('compatibility_script_sha256') != old_converter:
            reason = 'old_producer_identity_mismatch'
        elif not record.get('source_frame_contract') or not cached_materials_valid(record):
            reason = 'source_frame_or_graph_evidence_missing'
        elif not dependency_hashes_match(record,memo):
            reason = 'source_dependency_changed'
        else:
            try:
                for path_name,hash_name in (('canonical_path','asset_sha256'),('runtime_path','runtime_sha256')):
                    if memo.digest(record[path_name]) != record[hash_name]:
                        reason = 'source_or_runtime_changed'
            except (KeyError,OSError):
                reason = 'source_or_runtime_missing'
        if reason:
            skipped.append({'key':key,'asset_id':record.get('asset_id'),'reason':reason})
            continue
        record['probe_implementation_scope'] = {'schema':'source_preparation_scope.v1','mode':'native_importer_graph','sha256':new_scope}
        record['probe_implementation_sha256'] = new_full
        migrated.append({'key':key,'asset_id':record['asset_id'],'source_dependency_sha256':record['source_dependency_sha256']})
    backup = cache.with_name(cache.stem+'.before_native_migration_'+str(time.time_ns())+cache.suffix)
    shutil.copy2(cache,backup)
    payload['records'] = list(payload.get('lookup',{}).values())
    payload['probe_implementation_sha256'] = new_full
    atomic_json(cache,payload)
    receipt = {'schema':'rhg.native_probe_migration.v1','passed':True,'cache':str(cache),'backup':str(backup),
               'before_sha256':before,'after_sha256':DependencyHashMemo().digest(cache),
               'old_implementation_sha256':old_full,'new_implementation_sha256':new_full,
               'native_producer_scope_sha256':new_scope,'fresh_dependency_verification':True,
               'migrated_count':len(migrated),'migrated':migrated,'skipped':skipped}
    atomic_json(cache.with_name('native_probe_migration.json'),receipt)
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    for name in ('cache','old-code','old-helpers','new-code','new-helpers'):
        parser.add_argument('--'+name,type=Path,required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None)
    result = migrate(args.cache,args.old_code,args.old_helpers,args.new_code,args.new_helpers)
    print(json.dumps({key:result[key] for key in ('passed','migrated_count','before_sha256','after_sha256','native_producer_scope_sha256')}))
