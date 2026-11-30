"""CPU-only durable-payload and stage-recovery evidence, independent of production."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

REQUIRED_SCENE_FILES=('composition_manifest.runtime.json','SceneManifest.v16.json',
    'real_asset_import_audit.json','structural_material_manifest.json',
    'semantic_binding_audit.json','functional_dimension_audit.json',
    'annotation_dimension_consumption_report.json')
OPTIONAL_SCENE_FILES=('task_contract_v16.json','BenchmarkEpisode.v16.json',
    'geometry_audit.json','blender_report.json','asset_binding_report.json',
    'saved_blend_verification.json','render_audit.json','camera_manifest.json')


class HashMemo:
    def __init__(self):self.values={}

    def digest(self,path):
        path=Path(path);stat=path.stat()
        key=(str(path.resolve()),stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)
        if key not in self.values:
            digest=hashlib.sha256()
            with path.open('rb') as stream:
                for block in iter(lambda:stream.read(4*1024*1024),b''):digest.update(block)
            after=path.stat()
            if (after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns)!=key[1:]:
                raise ValueError('File changed while hashing: '+str(path))
            self.values[key]=digest.hexdigest()
        return self.values[key]


def read(path):return json.loads(Path(path).read_text())


def executed(stage):
    return (stage.get('passed') is True and stage.get('status')!='reused'
            and bool(stage.get('argv')) and stage.get('exit_code')==0
            and not stage.get('timeout_reason'))


def capture(run_root,memo=None):
    root=Path(run_root).resolve();memo=memo or HashMemo();report=read(root/'run_report.json')
    failures=[];payload={}
    for row in report.get('scenes',[]):
        sid=row['scene_id'];scene=root/sid
        for name in (*REQUIRED_SCENE_FILES,sid+'.blend'):
            path=scene/name
            if not path.is_file():failures.append('required_payload_missing:'+sid+'/'+name)
            else:payload[str(path.relative_to(root))]=memo.digest(path)
        for path in [*(scene/name for name in OPTIONAL_SCENE_FILES),*scene.glob('*.png')]:
            if path.is_file():payload[str(path.relative_to(root))]=memo.digest(path)
    package=root/'scene_package'
    for path in package.rglob('*') if package.exists() else []:
        if path.is_file() and not any(part in ('logs','run_history') for part in path.relative_to(package).parts) and path.name not in ('stage_checkpoints.json','acceptance_report.json','failure_report.json'):
            payload[str(path.relative_to(root))]=memo.digest(path)
    configuration=report.get('configuration') or {}
    ledger=Path(configuration.get('usage_ledger') or root/'committed_asset_usage.json')
    usage=read(ledger) if ledger.is_file() else {'counts':{},'scenes':{}}
    return {'schema':'recovery_evidence.v1','run_root':str(root),'durable_payload_sha256':payload,
        'run_report':report,'configuration':configuration,'code_identity':report.get('code_identity'),
        'library_identity':report.get('library_identity'),'usage_ledger_path':str(ledger),
        'usage_counts':usage.get('counts',{}),'usage_scenes':usage.get('scenes',{}),
        'capture_failures':failures,'initial_exit_code':report.get('exit_code')}


def validate(before,run_root,mode):
    after=capture(run_root);failures=list(before.get('capture_failures',[]))+after['capture_failures']
    report=after['run_report'];rows=report.get('scenes',[])
    if report.get('passed') is not True or report.get('exit_code')!=0:failures.append('new_run_not_passed')
    if not rows:failures.append('scene_evidence_missing')
    if [r.get('scene_id') for r in rows]!=[r.get('scene_id') for r in before['run_report'].get('scenes',[])]:failures.append('scene_set_changed')
    for field in ('configuration','code_identity','library_identity'):
        if not before.get(field) or not after.get(field):failures.append(field+'_evidence_missing')
        elif before[field]!=after[field]:failures.append(field+'_changed')
    for path,digest in before.get('durable_payload_sha256',{}).items():
        if after['durable_payload_sha256'].get(path)!=digest:failures.append('durable_payload_changed:'+path)
    stages=report.get('stages',[])+[stage for row in rows for stage in row.get('stages',[])]
    if mode=='after_assembly':
        if before.get('initial_exit_code')!=75 or before['run_report'].get('status')!='intentional_interruption':failures.append('initial_exit75_evidence_missing')
        for row in rows:
            selected={stage['name']:stage for stage in row.get('stages',[])}
            for name in ('bind','prepare_sources','assemble'):
                if selected.get(name,{}).get('status')!='reused' or selected.get(name,{}).get('passed') is not True:failures.append(row['scene_id']+':'+name+'_not_reused')
            for name in ('verify_saved_scene','overview_render'):
                stage=selected.get(name,{})
                if not executed(stage):failures.append(row['scene_id']+':'+name+'_not_executed')
            if row.get('usage_committed') is not True:failures.append(row['scene_id']+':usage_not_committed_once')
        package=next((stage for stage in report.get('stages',[]) if stage.get('name')=='package'),{})
        if not executed(package):failures.append('package_not_executed')
        old,new=before.get('usage_scenes',{}),after['usage_scenes']
        if any(new.get(key)!=value for key,value in old.items()):failures.append('previous_usage_commit_changed')
        additions={key:value for key,value in new.items() if key not in old}
        if len(additions)!=len(rows):failures.append('usage_commit_count_not_once_per_scene')
        expected=Counter(before.get('usage_counts',{}))
        for entry in additions.values():expected.update(entry.get('choices',[]))
        if dict(expected)!=after['usage_counts']:failures.append('usage_count_delta_incorrect')
    elif mode=='complete_reuse':
        if not stages or any(stage.get('status')!='reused' or stage.get('passed') is not True for stage in stages):failures.append('not_all_stages_reused')
        for row in rows:
            names={stage.get('name') for stage in row.get('stages',[])}
            for name in ('bind','prepare_sources','assemble','verify_saved_scene','overview_render'):
                if name not in names:failures.append(row['scene_id']+':'+name+'_evidence_missing')
        names={stage.get('name') for stage in report.get('stages',[])}
        for name in ('package','validate_package'):
            if name not in names:failures.append(name+'_evidence_missing')
        if after['usage_counts']!=before.get('usage_counts'):failures.append('usage_counts_changed')
        if after['usage_scenes']!=before.get('usage_scenes'):failures.append('usage_commits_changed')
        if any(row.get('usage_committed') is not False for row in rows):failures.append('usage_recommitted_or_missing')
        if after['durable_payload_sha256']!=before.get('durable_payload_sha256'):failures.append('primary_payload_set_changed')
    else:raise ValueError('Unknown recovery mode')
    return {'schema':'recovery_validation.v1','mode':mode,'passed':not failures,'failures':failures,
        'initial_exit_code':before.get('initial_exit_code'),'new_exit_code':report.get('exit_code'),
        'before_payload_sha256':before.get('durable_payload_sha256'),'after_payload_sha256':after['durable_payload_sha256'],
        'usage_counts_before':before.get('usage_counts'),'usage_counts_after':after['usage_counts'],
        'stage_evidence':stages}


def main():
    parser=argparse.ArgumentParser(description=__doc__);commands=parser.add_subparsers(dest='command',required=True)
    cap=commands.add_parser('capture');cap.add_argument('--run-root',required=True,type=Path);cap.add_argument('--snapshot',required=True,type=Path)
    check=commands.add_parser('validate');check.add_argument('--before',required=True,type=Path);check.add_argument('--run-root',required=True,type=Path);check.add_argument('--out-report',required=True,type=Path);check.add_argument('--mode',required=True,choices=('after_assembly','complete_reuse'))
    args=parser.parse_args()
    try:result=capture(args.run_root) if args.command=='capture' else validate(read(args.before),args.run_root,args.mode)
    except (OSError,ValueError,KeyError,TypeError) as error:result={'passed':False,'failures':[type(error).__name__+': '+str(error)]}
    target=args.snapshot if args.command=='capture' else args.out_report
    target.parent.mkdir(parents=True,exist_ok=True);target.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({'report':str(target),'passed':result.get('passed',not result.get('capture_failures',result.get('failures',[])))}))
    return 0 if result.get('passed',not result.get('capture_failures',result.get('failures',[]))) else 1


if __name__=='__main__':raise SystemExit(main())
