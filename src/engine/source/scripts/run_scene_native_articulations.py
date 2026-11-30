"""Default scene gate: preserve selected native graphs and test them in the whole house."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import rhg_paths
import argparse
import gzip
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts/internal/scene_generation/real_assets'))
from native_scene_contract import catalog_path, select, sha
from scene_worker_transport import ssh_options,transfer,call


def wait_for_selected_native_transfer(catalog, entries):
    """仅在显式本地镜像续跑时等待当前房屋实际使用的依赖。"""
    inventory = os.environ.get('RHG_NATIVE_TRANSFER_FILE_LIST')
    if not inventory or not entries:
        return
    files = [Path(rhg_paths.resolve('${RHG_NATIVE_TRANSFER_ROOT}'))/line for line in Path(inventory).read_text().splitlines() if line]
    required = set()
    for entry in entries:
        row = entry['catalog_record']
        for relative in (row['bundle'], str(Path(row['report']).parent)):
            directory = catalog.parent/relative
            members = [path for path in files if path.is_relative_to(directory)]
            if not members:
                raise ValueError('原生关节传输清单没有当前房屋所需目录：'+str(directory))
            required.update(members)
    started = time.monotonic()
    while not all(path.is_file() for path in required):
        if time.monotonic()-started > 1500:
            raise TimeoutError('当前房屋原生关节依赖直传等待超过1500秒，未启动原生物理验收')
        print(json.dumps({'event':'native_dependency_wait','required_files':len(required),
                          'missing_files':sum(not path.is_file() for path in required)}),flush=True)
        time.sleep(15)


def main():
    p=argparse.ArgumentParser();p.add_argument('--scene',type=Path,required=True)
    p.add_argument('--library-root',type=Path,required=True);p.add_argument('--catalog',type=Path)
    p.add_argument('--worker-config',type=Path);p.add_argument('--policy',choices=['reuse_native','disabled'],default='reuse_native')
    a=p.parse_args();scene=a.scene.resolve();m=json.loads((scene/'composition_manifest.runtime.json').read_text())
    catalog=catalog_path(a.library_root,a.catalog) if a.policy!='disabled' else None
    selection=select(m,a.library_root,catalog,a.policy)
    (scene/'native_articulation_policy.json').write_text(json.dumps({'policy':a.policy,'required_receipt':True}))
    result={'schema':'rhg.scene_native_gate.v1','passed':False,'policy':a.policy,
        'manifest_sha256':sha(scene/'composition_manifest.runtime.json'),'blend_sha256':sha(scene/(m['scene_id']+'.blend')),
        **{k:v for k,v in selection.items() if k!='entries'},'physical_reports':[],'evidence_sha256':{},
        'online_llm_calls':0,'robot_manipulation':False,'catalog_sha256':sha(catalog) if catalog else None}
    receipt=scene/'native_articulation_verification.json'
    def save():receipt.write_text(json.dumps(result,indent=2))
    save()
    if selection['errors']:raise ValueError('Native scene selection failed: '+json.dumps(selection['errors']))
    if not selection['entries']:
        result.update(passed=True,status='no_native_entities' if a.policy!='disabled' else 'disabled_control',
                      active_runtime='door_physics/runtime/articulated_scene.usdc' if (scene/'door_physics/runtime/articulated_scene.usdc').is_file() else None);save();return 0
    wait_for_selected_native_transfer(catalog, selection['entries'])
    out=scene/'native_articulations'
    if out.exists():out.rename(scene/('native_articulations_attempt_'+uuid.uuid4().hex))
    out.mkdir();selected=json.loads(catalog.read_text());ids={e['entity']['asset_id'] for e in selection['entries']}
    selected['records']=[r for r in selected['records'] if r['asset_id'] in ids]
    selected['scene_selection_source_sha256']=sha(catalog)
    (out/'catalog').mkdir();(out/'catalog/catalog.json').write_text(json.dumps(selected,indent=2))
    for row in selected['records']:
        for directory in (row['bundle'],str(Path(row['report']).parent)):
            src=(catalog.parent/directory).resolve()
            if not src.is_relative_to(catalog.parent.resolve()):raise ValueError('Native catalog path escapes release')
            shutil.copytree(src,out/'catalog'/directory,dirs_exist_ok=True,copy_function=shutil.copyfile)
    (out/'selection.json').write_text(json.dumps(selection,indent=2))
    shutil.copyfile(scene/'door_physics/input.json.gz',out/'house.json.gz')
    shutil.copyfile(scene/'door_physics/runtime/articulated_scene.usdc',out/'house.usdc')
    registration=a.worker_config or Path.home()/'.config/rhg/door_physics.json'
    config=json.loads(registration.read_text())
    if config.get('candidate_workers'):
        from articulation_worker_pool import resolve_scene_worker
        config=resolve_scene_worker(config)
        (out/'worker_selection.json').write_text(json.dumps(config,indent=2))
    host=config.get('host')
    options=ssh_options(config) if host else []
    if host:
        if host.startswith('-') or any(c.isspace() for c in host):raise ValueError('Invalid worker host')
        ssh=['ssh',*options,'-p',str(config.get('port',22)),host];scp=['scp',*options,'-P',str(config.get('port',22))]
        remote=Path(config['work_root'])/('scene_native_'+uuid.uuid4().hex);working=remote/'native_articulations';repo=remote/'repo'
        transfer([*ssh,shlex.join(['mkdir','-p',str(repo/'scripts'),str(repo/'packages/asset_registry')])],check=True,timeout=45)
        for relative in ('scripts/isaac_compile_native_scene.py','scripts/isaac_validate_native_articulations.py','scripts/physics_app.py','packages/asset_registry/articulation.py'):
            transfer([*scp,str(ROOT/relative),host+':'+str(repo/relative)],check=True,timeout=180)
        transfer([*scp,'-r',str(out),host+':'+str(remote)+'/'],check=True,timeout=600)
    else:working=out;repo=ROOT
    def run(script,argv,log):
        command=['env','CUDA_VISIBLE_DEVICES='+str(config.get('gpu','0')),'OMNI_KIT_ACCEPT_EULA=YES','ACCEPT_EULA=Y','PRIVACY_CONSENT=Y','OMP_NUM_THREADS=4',config['python'],str(repo/'scripts'/script),*map(str,argv)]
        with log.open('w') as f:
            return call([*ssh,shlex.join(command)] if host else command,stdout=f,stderr=subprocess.STDOUT,timeout=900).returncode
    if run('isaac_compile_native_scene.py',['--input',working],out/'compile.log'):
        raise RuntimeError('Native scene graph compilation failed')
    if host:transfer([*scp,'-r',host+':'+str(working/'runtime'),str(out)],check=True,timeout=300)
    bindings=json.loads((out/'runtime/bindings.json').read_text())['bindings'];passed=True;warnings=[]
    for i,binding in enumerate(bindings):
        target=working/'checks'/str(i)
        expected=next(x['catalog_record'] for x in selection['entries'] if x['entity']['entity_id']==binding['entity_id'])
        protocol=expected.get('validation_protocol', {})
        code=run('isaac_validate_native_articulations.py',['--bundle',working/'catalog'/binding['bundle'],
                 '--out',target,'--existing-scene',working/'runtime/scene.usdc','--asset-root',binding['instance'],
                 '--operation-order',protocol.get('operation_order','simultaneous'),
                 '--readback-frames',protocol.get('readback_frames','authored'),
                 '--anchor-frame-mode',protocol.get('anchor_frame_mode','authored_matrix'),
                 '--drive-wakeup',protocol.get('drive_wakeup','source_default'),
                 '--phase-seconds',str(protocol.get('phase_seconds',5.))],out/f'physics_{i}.log')
        if host:
            (out/'checks').mkdir(exist_ok=True)
            transfer([*scp,'-r',host+':'+str(target),str(out/'checks')],check=True,timeout=300)
        report=out/'checks'/str(i)/'report.json';physical=json.loads(report.read_text())
        if (physical.get('context_scene_sha256')!=sha(out/'runtime/scene.usdc') or
                physical['source_sha256']!=expected['source_sha256'] or
                physical['joint_denominator']!=expected['movable_joint_count'] or
                physical.get('operation_order','simultaneous')!=protocol.get('operation_order','simultaneous') or
                physical.get('readback_frame_mode','authored')!=protocol.get('readback_frames','authored') or
                physical.get('anchor_frame_mode','authored_matrix')!=protocol.get('anchor_frame_mode','authored_matrix') or
                physical.get('drive_wakeup','source_default')!=protocol.get('drive_wakeup','source_default') or
                physical.get('phase_seconds',5.)!=protocol.get('phase_seconds',5.)):
            raise ValueError('Native scene physics receipt belongs to another context or source')
        passed=passed and code==0 and physical['passed'] and not physical['negative_control']
        result['physical_reports'].append(str(report.relative_to(scene)))
        warnings.extend(line for line in (out/f'physics_{i}.log').read_text(errors='replace').splitlines() if 'SDF' in line and 'warning' in line.lower())
    evidence={str(p.relative_to(scene)):sha(p) for p in out.rglob('*') if p.is_file() and p.suffix!='.log'}
    result.update(passed=passed,status='native_graphs_tested_in_scene',evidence_sha256=evidence,
        active_runtime='native_articulations/runtime/scene.usdc',collision_warnings=warnings,
        collision_quality='requires_review' if warnings else 'not_separately_certified',bindings=bindings)
    save();return 0 if passed else 1


if __name__=='__main__':raise SystemExit(main())
