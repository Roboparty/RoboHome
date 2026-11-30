"""Bound Blender import batches and retain completed evidence across source crashes."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import time

from probe_selected_assets import source_key, unscaled_transform
from source_probe_contract import (implementation_signature, configure_preparation_context,
                                    record_preparation_scope)
from stage_checkpoint import atomic_json, HashMemo
import os


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--helpers-dir',type=Path,required=True)
    parser.add_argument('--blender',required=True)
    parser.add_argument('--chunk-size',type=int,default=8)
    parser.add_argument('--chunk-timeout-s',type=int,default=180)
    args = parser.parse_args()
    if args.chunk_size < 1 or args.chunk_timeout_s < 1:
        parser.error('chunk limits must be positive')
    code = Path(__file__).resolve().parent
    version = os.environ.get('RHG_PREPARATION_BLENDER_VERSION')
    configure_preparation_context([p for p in os.environ.get('RHG_MDL_SEARCH_PATH','').split(os.pathsep) if p],version)
    signature = implementation_signature(code,args.helpers_dir)
    original = json.loads(args.manifest.read_text())
    entities = original.get('entities',[])
    directory = args.manifest.parent/'source_preparation_batches'/str(time.time_ns())
    directory.mkdir(parents=True)
    memo = HashMemo()
    report = {'schema':'rhg.resilient_source_preparation.v1','input_manifest':str(args.manifest),
              'input_sha256':memo.digest(args.manifest),'requested_entity_count':len(entities),
              'chunk_size':args.chunk_size,'chunks':[],'process_failures':[]}
    queue = [entities[start:start+args.chunk_size] for start in range(0,len(entities),args.chunk_size)]
    serial = 0
    while queue:
        batch = queue.pop(0)
        subdir = directory/f'chunk_{serial:03d}'
        serial += 1
        subdir.mkdir()
        manifest = subdir/'manifest.json'
        atomic_json(manifest,dict(original,entities=batch))
        journal = subdir/'journal'
        log_path = subdir/'blender.log'
        command = [args.blender,'--factory-startup','--background','--threads',str(os.environ.get('OMP_NUM_THREADS','4')),
                   '--python-exit-code','1','--python',str(code/'probe_journal_entry.py'),
                   '--','--manifest',str(manifest),'--out',str(args.out),'--helpers-dir',str(args.helpers_dir),
                   '--journal-dir',str(journal)]
        start = time.monotonic()
        with log_path.open('w') as log:
            try:
                result = subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,
                                        timeout=args.chunk_timeout_s)
                exit_code = result.returncode
            except subprocess.TimeoutExpired:
                exit_code = 124
        record = {'manifest':str(manifest),'log':str(log_path),'exit_code':exit_code,
                  'elapsed_s':round(time.monotonic()-start,3),'entity_count':len(batch)}
        report['chunks'].append(record)
        print(json.dumps({'event':'source_preparation_chunk',**record}),flush=True)
        if exit_code not in (0,1):
            cache = json.loads(args.out.read_text()) if args.out.is_file() else {'lookup':{},'records':[]}
            lookup = cache.setdefault('lookup',{})
            completed = set()
            for path in journal.glob('*.json'):
                saved = json.loads(path.read_text())
                if saved['manifest_sha256'] != memo.digest(manifest):
                    raise ValueError('Source journal belongs to another import batch')
                item = saved['record']
                lookup[item['key']] = item
                completed.add(item['key'])
            starts = re.findall(r'^SOURCE_PROBE_START (\S+) (.+)$',log_path.read_text(errors='replace'),re.M)
            active_id = starts[-1][0] if starts else None
            remaining = []
            for entity in batch:
                transform = unscaled_transform(entity['canonical_transform'],entity['uniform_scale'])
                key = source_key(entity,transform)
                if key in completed:
                    continue
                if entity['entity_id'] != active_id and len(batch) > 1:
                    remaining.append([entity])
                    continue
                failure = {'key':key,'asset_id':entity['asset_id'],'canonical_path':entity['canonical_path'],
                           'runtime_path':entity.get('runtime_path') or entity['canonical_path'],
                           'asset_sha256':entity['asset_sha256'],
                           'runtime_sha256':entity.get('runtime_sha256') or entity['asset_sha256'],
                           'canonical_transform':transform,'canonical_front_axis':entity.get('canonical_front_axis'),
                           'source_frame_contract':{name:entity.get(name) for name in ('canonical_front_axis','units','up_axis')},
                           'blender_version':version,'passed':False,
                           'error':'source_importer_process_failure_exit_'+str(exit_code),
                           'failure_classification':'runtime_process_failure_not_asset_quality_rejection',
                           'failure_scope':'current_run_only_do_not_publish_as_permanent_source_rejection',
                           'process_log':str(log_path),'probe_implementation_sha256':signature,
                           'source_dependency_sha256':{entity['canonical_path']:entity['asset_sha256'],
                               entity.get('runtime_path') or entity['canonical_path']:entity.get('runtime_sha256') or entity['asset_sha256']}}
                failure['probe_implementation_scope'] = record_preparation_scope(failure)
                lookup[key] = failure
                report['process_failures'].append({'entity_id':entity['entity_id'],'asset_id':entity['asset_id'],
                                                  'exit_code':exit_code,'log':str(log_path)})
            cache.update(schema='real_asset_source_geometry_probe.v2',probe_implementation_sha256=signature,
                         records=[{k:v for k,v in row.items() if k in ('key','asset_id','passed','error','dimensions_m')}
                                  for row in lookup.values()],records_are_summaries=True)
            atomic_json(args.out,cache)
            queue = remaining+queue
    if not args.out.is_file():
        raise ValueError('Source preparation produced no cache')
    cache = json.loads(args.out.read_text())
    records = cache.get('lookup',{})
    keys = {source_key(e,unscaled_transform(e['canonical_transform'],e['uniform_scale'])) for e in entities}
    report['completed_source_count'] = sum(key in records for key in keys)
    report['passed_source_count'] = sum(records.get(key,{}).get('passed') is True for key in keys)
    report['failed_or_missing_source_count'] = len(keys)-report['passed_source_count']
    report['all_requests_recorded'] = report['completed_source_count'] == len(keys)
    cache.update(source_count=len(records),selected_source_count=len(keys),
                 failed_count=report['failed_or_missing_source_count'],
                 historical_failed_count=sum(not row.get('passed') for row in records.values()),
                 passed=report['failed_or_missing_source_count']==0)
    atomic_json(args.out,cache)
    atomic_json(directory/'report.json',report)
    print(json.dumps({'event':'resilient_source_preparation_complete','report':str(directory/'report.json'),
                      'passed_sources':report['passed_source_count'],'failed_or_missing':report['failed_or_missing_source_count']}),flush=True)
    return 0 if not report['failed_or_missing_source_count'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
