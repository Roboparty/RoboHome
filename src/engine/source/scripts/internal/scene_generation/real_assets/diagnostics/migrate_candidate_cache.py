"""Explicitly migrate a verified v1 pool when retrieval code is unchanged."""
import argparse
import fcntl
import json
from pathlib import Path
import shutil
import sys

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE))
from bind_fixed_layout import retrieval_implementation_fingerprint
from stage_checkpoint import HashMemo, atomic_json, fingerprint


def migrate(library,helpers,cache,old_binding):
    memo = HashMemo()
    current = retrieval_implementation_fingerprint()
    if retrieval_implementation_fingerprint(old_binding.read_text()) != current:
        raise ValueError('retrieval implementation changed; cold preparation required')
    identity = {'schema':2,'library':memo.hashes([library/'registry/asset_index.sqlite3',library/'registry/manifest.json']),
                'binder_retrieval':current,'retrieval':memo.hashes([*helpers.glob('*.py'),*(helpers/'base').rglob('*.py')])}
    key = fingerprint(identity)
    binding_path = str((CODE/'bind_fixed_layout.py').resolve())
    old_hash = memo.digest(old_binding)
    with (cache/'candidate_pool.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for receipt in sorted(cache.glob('candidate_pool_*.receipt.json')):
            saved = json.loads(receipt.read_text())
            old_identity = saved['identity']
            if old_identity.get('schema') != 1 or old_identity['library'] != identity['library']:
                continue
            retrieval = dict(old_identity['retrieval'])
            if retrieval.pop(binding_path,None) != old_hash or retrieval != identity['retrieval']:
                continue
            source = receipt.with_name(receipt.name.replace('.receipt.json','.json'))
            source_hash = memo.digest(source)
            if source_hash != saved['pool_sha256']:
                raise ValueError('old pool content hash mismatch')
            target = cache/('candidate_pool_'+key+'.json')
            if target.exists() and memo.digest(target) != source_hash:
                raise ValueError('migration destination already has different content')
            if not target.exists():
                temporary = target.with_suffix('.migration.tmp')
                shutil.copyfile(source,temporary)
                temporary.replace(target)
            atomic_json(cache/('candidate_pool_'+key+'.receipt.json'),{'identity':identity,'pool_sha256':source_hash})
            return {'passed':True,'source':str(source),'destination':str(target),'pool_sha256':source_hash,
                    'old_binding_sha256':old_hash,'retrieval_implementation_sha256':current,
                    'library':identity['library'],'helper_code':identity['retrieval'],
                    'cold_cost_reused':True,'historical_runtime_dependency_added':False}
    raise ValueError('no matching verified v1 cache receipt')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library-root',type=Path,required=True)
    parser.add_argument('--helpers-dir',type=Path,required=True)
    parser.add_argument('--cache-root',type=Path,required=True)
    parser.add_argument('--old-binding-source',type=Path,required=True)
    parser.add_argument('--report',type=Path,required=True)
    args = parser.parse_args()
    result = migrate(args.library_root,args.helpers_dir,args.cache_root,args.old_binding_source)
    atomic_json(args.report,result)
    print(json.dumps(result,indent=2))
