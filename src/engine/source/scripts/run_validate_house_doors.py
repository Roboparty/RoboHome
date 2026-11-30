"""Run the generated-door gate locally or on an explicitly configured worker."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import uuid
from scene_worker_transport import ssh_options,transfer,call

ROOT=Path(__file__).resolve().parents[1]
CODE=ROOT/'scripts/internal/scene_generation/real_assets'


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(args,log,**kwargs):
    with Path(log).open('w') as f:
        return call(args,stdout=f,stderr=subprocess.STDOUT,timeout=900,**kwargs).returncode


def main():
    p=argparse.ArgumentParser();p.add_argument('--scene',type=Path,required=True);p.add_argument('--blender',required=True)
    p.add_argument('--worker-config',type=Path);p.add_argument('--gpu',default='0')
    a=p.parse_args();scene=a.scene.resolve();out=scene/'door_physics'
    if out.exists():
        # An interrupted attempt is evidence, not a resumable mutable success.
        out.rename(scene/('door_physics_attempt_'+uuid.uuid4().hex))
    out.mkdir(exist_ok=False)
    registration=a.worker_config or Path(os.environ.get('RHG_DOOR_PHYSICS_CONFIG',Path.home()/'.config/rhg/door_physics.json'))
    config=json.loads(registration.read_text()) if registration.is_file() else {}
    if config.get('candidate_workers'):
        from articulation_worker_pool import resolve_scene_worker
        config=resolve_scene_worker(config)
        (out/'worker_selection.json').write_text(json.dumps(config,indent=2))
    python=config.get('python') or os.environ.get('RHG_PHYSICS_PYTHON')
    if not python:raise RuntimeError('Door physics runtime unavailable; configure RHG_PHYSICS_PYTHON or ~/.config/rhg/door_physics.json')
    payload=out/'input.json.gz'
    command=[a.blender,'-b','--threads','4','--python-exit-code','1','--python',str(CODE/'export_door_physics.py'),'--','--scene',str(scene),'--out',str(payload)]
    if run(command,out/'export.log'):raise RuntimeError('Door physics source export failed')
    sweep=out/'mesh_sweep.json'
    if run([a.blender,'-b','--threads','4','--python-exit-code','1','--python',str(CODE/'verify_door_sweep.py'),'--','--input',str(payload),'--out',str(sweep)],out/'sweep.log'):
        raise RuntimeError('Door sweep process failed')
    worker=ROOT/'scripts/isaac_validate_house_doors.py';runtime_out=out/'runtime'
    if config.get('host'):
        host=config['host'];port=str(config.get('port',22))
        if host.startswith('-') or any(c.isspace() for c in host):raise ValueError('Invalid SSH destination')
        options=ssh_options(config)
        ssh=['ssh',*options,'-p',port,host];scp=['scp',*options,'-P',port]
        remote=Path(config['work_root'])/('door_'+uuid.uuid4().hex)
        transfer([*ssh,shlex.join(['mkdir','-p',str(remote)])],check=True,timeout=45)
        transfer([*scp,str(payload),str(worker),str(ROOT/'scripts/physics_app.py'),host+':'+str(remote)+'/'],check=True,timeout=180)
        gpu=str(config.get('gpu',a.gpu))
        argv=['env','OMNI_KIT_ACCEPT_EULA=YES','ACCEPT_EULA=Y','PRIVACY_CONSENT=Y','OMP_NUM_THREADS=4',
              'CUDA_VISIBLE_DEVICES='+gpu,python,str(remote/worker.name),'--input',str(remote/payload.name),
              '--out',str(remote/'runtime'),'--gpu','0']
        code=run([*ssh,shlex.join(argv)],out/'physics.log')
        transfer([*scp,'-r',host+':'+str(remote/'runtime'),str(out)],check=True,timeout=180)
        execution={'host':host,'gpu':gpu,'remote_workdir':str(remote),'transfer':'server_to_server',
                   'runtime_mode':config.get('runtime_mode','standard_simulation_app')}
    else:
        env=dict(os.environ,CUDA_VISIBLE_DEVICES=str(config.get('gpu',a.gpu)),OMNI_KIT_ACCEPT_EULA='YES',ACCEPT_EULA='Y',PRIVACY_CONSENT='Y')
        code=run([python,str(worker),'--input',str(payload),'--out',str(runtime_out),'--gpu','0'],out/'physics.log',env=env)
        execution={'host':'local_worker','gpu':a.gpu}
    physics=json.loads((runtime_out/'report.json').read_text());geometry=json.loads(sweep.read_text())
    if physics['input_sha256']!=sha(payload):raise ValueError('Physics receipt belongs to another source input')
    original=json.loads((scene/'composition_manifest.runtime.json').read_text())
    sys.path.insert(0,str(CODE))
    from door_leaf_fallback import retained_doors
    expected={d['door_id'] for d in retained_doors(original['floor_plan'],original.get('door_leaf_fallback'))}
    if {d['door_id'] for d in physics['doors']}!=expected or {d['door_id'] for d in geometry['doors']}!=expected:
        raise ValueError('Door denominator differs from the generated scene')
    motion_check = None
    if physics.get('resource_allocation'):
        execution['requested_gpu']=execution.get('gpu')
        execution['gpu']=str(physics['resource_allocation']['actual_gpu'])
        execution['resource_allocation']=physics['resource_allocation']
    shell_path = scene/'shell_geometry_input.json'
    shell = json.loads(shell_path.read_text()) if shell_path.exists() else {}
    if 'door_motion_volumes' in shell:
        sys.path.insert(0,str(CODE))
        from door_motion_envelope import from_physics_input
        with gzip.open(payload,'rt') as f: exported=json.load(f)
        actual={(r['door_id'],tuple(r['opening_range_deg'])):r for r in from_physics_input(exported)}
        planned={(r['door_id'],tuple(r['opening_range_deg'])):r for r in shell['door_motion_volumes']}
        same_ids=set(actual)==set(planned)
        difference=(max(abs(a-b) for key in actual for pa,pb in zip(actual[key]['bounds_xyz_m'],planned[key]['bounds_xyz_m'])
                        for a,b in zip(pa,pb)) if same_ids and actual else 0. if same_ids else float('inf'))
        motion_check={'passed':same_ids and difference<=1e-5,'maximum_bound_difference_m':difference,
            'shell_input_sha256':sha(shell_path),'physics_input_sha256':sha(payload),
            'actual_volumes':list(actual.values()),'scope':'planned door motion bounds versus independently exported assembled collision geometry'}
        (out/'motion_envelope_verification.json').write_text(json.dumps(motion_check,indent=2))
    passed=code==0 and physics['passed'] and geometry['passed'] and (motion_check is None or motion_check['passed'])
    evidence={str(p.relative_to(scene)):sha(p) for p in [payload,sweep,runtime_out/'report.json',runtime_out/'trace.json',runtime_out/'articulated_scene.usdc']}
    if motion_check is not None:
        evidence['door_physics/motion_envelope_verification.json']=sha(out/'motion_envelope_verification.json')
    result={'schema':'rhg.house_door_gate.v1','passed':passed,'door_denominator':len(expected),
        'source_blend_sha256':physics['source_blend_sha256'],'physics_passed':physics['passed'],
        'independent_mesh_sweep_passed':geometry['passed'],'execution':execution,'evidence_sha256':evidence,
        'source_worker_sha256':sha(worker),'robot_manipulation':False}
    result['door_motion_envelope_verification']=motion_check
    (scene/'door_physics_verification.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result),flush=True);return 0 if passed else 1


if __name__=='__main__':raise SystemExit(main())
