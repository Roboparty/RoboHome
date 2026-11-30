#!/usr/bin/env python3
"""Select from the complete SQLite for an existing house/request, then prepare misses.

This entry is independent of the three-bedroom test template. It never generates
an arbitrary floor plan or executes robot tasks. Output must be a new directory.
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path


def restore_runtime_environment(runtime_path, receipt_path=None):
    """Restore the source-bound frame map lost when loading a saved runtime."""
    receipt_path=Path(receipt_path or Path(runtime_path).parent/'runtime-prep.json')
    if not receipt_path.is_file():
        if not os.environ.get('RHG_COLLISION_FRAME_MAPPINGS'):
            raise ValueError('Provide --runtime-prep or RHG_COLLISION_FRAME_MAPPINGS for the actual runtime')
        return
    receipt=json.loads(receipt_path.read_text())
    path=Path(receipt['environment']['RHG_COLLISION_FRAME_MAPPINGS'])
    if hashlib.sha256(path.read_bytes()).hexdigest()!=receipt['collision_sha256']:
        raise ValueError('Runtime collision frame mapping hash mismatch')
    os.environ['RHG_COLLISION_FRAME_MAPPINGS']=str(path)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runtime',type=Path,required=True)
    p.add_argument('--runtime-prep',type=Path,help='Runtime environment receipt; defaults to runtime.json sibling runtime-prep.json')
    p.add_argument('--request',type=Path,required=True,help='Original requirements before automatic domains')
    p.add_argument('--scene-spec',type=Path,required=True,help='Actual room dimensions, zones, function and style')
    p.add_argument('--engine',type=Path,default=Path(__file__).resolve().parent/'engine')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--seed',type=int,default=0)
    p.add_argument('--batch-size',type=int,default=4)
    p.add_argument('--retrieval-rounds',type=int,default=3)
    p.add_argument('--preparation-budget',type=int,default=6)
    p.add_argument('--appearance-index',type=Path,help='Override the configured complete source appearance SQLite')
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=False)
    from prepare_task_runtime import _native
    _native(a.engine)
    restore_runtime_environment(a.runtime,a.runtime_prep)
    from dynamic_selection import prepare_dynamic_domains
    read=lambda x:json.loads(x.read_text())
    from style_sources import resolve_appearance_index
    source_runtime=read(a.runtime)
    source_runtime['appearance_index']=resolve_appearance_index(source_runtime,a.appearance_index)
    runtime,request,report=prepare_dynamic_domains(source_runtime,read(a.request),read(a.scene_spec),a.output,
        seed=a.seed,batch_size=a.batch_size,max_rounds=a.retrieval_rounds,max_new_assets=a.preparation_budget)
    for name,value in [('runtime.selected.json',runtime),('request.selected.json',request)]:
        (a.output/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    print(json.dumps(dict(passed=report['passed'],status=report['status'],output=str(a.output)),ensure_ascii=False))
    return 0 if report['passed'] else 2

if __name__=='__main__':raise SystemExit(main())
