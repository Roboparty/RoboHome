"""Explicit migration of a verified pool after a rejection-only semantic change."""
import argparse
import ast
import copy
import fcntl
import json
from pathlib import Path
import shutil
import sys

CODE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE))
from bind_fixed_layout import retrieval_implementation_fingerprint
from stage_checkpoint import HashMemo,atomic_json,fingerprint

GUARD = '''def semantic_match(key, candidate):
    classified = classified_source_category(candidate)
    compatible = {'lamp':{'lamp'},'chair':{'dining_chair'},'bookcase':{'bookcase','cabinet'},
                  'sink':{'sink','kitchen_sink'}}
    if classified and key not in compatible[classified]:
        return False
'''


def restrictive_proof(old_source,new_source):
    old,new=ast.parse(old_source),ast.parse(new_source)
    def function(tree,name):
        matches=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name==name]
        if len(matches)!=1: raise ValueError('missing or ambiguous '+name)
        return matches[0]
    old_match,new_match=function(old,'semantic_match'),function(new,'semantic_match')
    expected=ast.parse(GUARD).body[0]
    dump=lambda node:ast.dump(node,include_attributes=False)
    if dump(ast.Module(body=new_match.body[:3],type_ignores=[])) != dump(ast.Module(body=expected.body,type_ignores=[])):
        raise ValueError('semantic change is not the approved rejection-only guard')
    reduced=copy.deepcopy(new)
    reduced_match=function(reduced,'semantic_match')
    reduced_match.body=reduced_match.body[3:]
    if dump(reduced_match)!=dump(old_match):
        raise ValueError('legacy semantic matching changed beyond restrictive guard')
    classifier=function(reduced,'classified_source_category')
    # The guard invokes a pure predicate, with no candidate or external mutations.
    forbidden=(ast.Import,ast.ImportFrom,ast.Global,ast.Nonlocal,ast.AugAssign,ast.Delete,ast.Raise,ast.With,ast.Try,ast.Yield,ast.Await)
    if any(isinstance(node,forbidden) for node in ast.walk(classifier)):
        raise ValueError('classifier contains side effects')
    for node in ast.walk(classifier):
        if isinstance(node,ast.Assign) and any(not isinstance(target,ast.Name) for target in node.targets):
            raise ValueError('classifier mutates nonlocal data')
        if isinstance(node,ast.Call):
            name=ast.unparse(node.func)
            if name not in {'str','candidate.get',"' '.join",'re.search'} and not (isinstance(node.func,ast.Attribute) and node.func.attr in {'lower','replace'}):
                raise ValueError('classifier contains unapproved call '+name)
    reduced.body.remove(classifier)
    old_fp=retrieval_implementation_fingerprint(old_source)
    reduced_fp=retrieval_implementation_fingerprint(ast.unparse(reduced))
    if old_fp!=reduced_fp:
        raise ValueError('other retrieval implementation changed')
    return {'rejection_only_guard':True,'legacy_match_ast_equal':True,'remaining_retrieval_ast_equal':True,
            'classifier_pure_allowlisted_calls':True,'old_retrieval_fingerprint':old_fp,
            'new_retrieval_fingerprint':retrieval_implementation_fingerprint(new_source)}


def migrate(library,helpers,cache,old_binding,source_pool,expected_pool_sha256):
    library,helpers,cache,old_binding,source_pool=map(Path,(library,helpers,cache,old_binding,source_pool))
    memo=HashMemo()
    proof=restrictive_proof(old_binding.read_text(),(CODE/'bind_fixed_layout.py').read_text())
    identity={'schema':2,'library':memo.hashes([library/'registry/asset_index.sqlite3',library/'registry/manifest.json']),
              'retrieval':memo.hashes([*helpers.glob('*.py'),*(helpers/'base').rglob('*.py')]),
              'binder_retrieval':proof['new_retrieval_fingerprint']}
    with (cache/'candidate_pool.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        saved=json.loads(source_pool.with_name(source_pool.stem+'.receipt.json').read_text())
        old_identity={**identity,'binder_retrieval':proof['old_retrieval_fingerprint']}
        if saved.get('identity')!=old_identity:
            raise ValueError('old receipt library/helper/retrieval identity mismatch')
        if source_pool.name!='candidate_pool_'+fingerprint(old_identity)+'.json':
            raise ValueError('old pool filename identity mismatch')
        digest=memo.digest(source_pool)
        if digest!=expected_pool_sha256 or digest!=saved.get('pool_sha256'):
            raise ValueError('old pool content hash mismatch')
        payload=json.loads(source_pool.read_text())
        if not isinstance(payload.get('candidates'),list) or not isinstance(payload.get('diagnostics'),dict):
            raise ValueError('malformed normalized pool')
        target=cache/('candidate_pool_'+fingerprint(identity)+'.json')
        if target.exists() and memo.digest(target)!=digest:
            raise ValueError('destination has different content')
        if not target.exists():
            temporary=target.with_suffix('.migration.tmp')
            shutil.copyfile(source_pool,temporary)
            temporary.replace(target)
        receipt={'identity':identity,'pool_sha256':digest}
        atomic_json(target.with_name(target.stem+'.receipt.json'),receipt)
        report={'schema':'rhg.restrictive_semantic_pool_migration.v1','passed':True,'source':str(source_pool),
                'destination':str(target),'pool_sha256':digest,'old_binding_sha256':memo.digest(old_binding),
                'new_binding_sha256':memo.digest(CODE/'bind_fixed_layout.py'),'old_identity':old_identity,'new_identity':identity,
                'ast_proof':proof,'candidate_count':len(payload['candidates']),
                'pool_relationship':'old_normalized_candidates_are_safe_superset',
                'final_filter':'current semantic_match reapplied by choose_candidate for every binding slot',
                'source_dependencies_and_preparation':'must be freshly validated by normal final binding gates',
                'historical_runtime_dependency_added':False,'cold_scan_performed':False}
        return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('library-root','helpers-dir','cache-root','old-binding-source','source-pool','report'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--expected-pool-sha256',required=True)
    args=parser.parse_args()
    report=migrate(args.library_root,args.helpers_dir,args.cache_root,args.old_binding_source,args.source_pool,args.expected_pool_sha256)
    atomic_json(args.report,report)
    print(json.dumps(report,indent=2))
