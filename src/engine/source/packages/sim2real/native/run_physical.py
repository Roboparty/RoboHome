"""Bounded isolated native task invocation; acceptance remains independently reviewed."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import time
import shutil
import hashlib
from .checked_runner import runtime_environment
from .owned_process import wait_owned_process


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('python','sdk-root','assets','out','task','physical-scene','grasp-plan','rug-contact-contract','payload-screen'):
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--pythonpath',type=Path,action='append',default=[])
    parser.add_argument('--source-blend-sha256',required=True)
    parser.add_argument('--gpu',default='0')
    parser.add_argument('--duration',type=float,default=240.)
    parser.add_argument('--timeout',type=float,default=1800.)
    args=parser.parse_args()
    if args.out.exists(): raise ValueError('Output must be new')
    runtime=args.out.with_name(args.out.name+'_runtime')
    frozen=args.out.with_name(args.out.name+'_inputs')
    frozen.mkdir(parents=True,exist_ok=False)
    source_root=Path(__file__).resolve().parents[1]
    shutil.copytree(source_root,frozen/'repo/packages/sim2real',ignore=shutil.ignore_patterns('__pycache__'))
    source_hashes={str(p.relative_to(frozen)):hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in frozen.rglob('*') if p.is_file()}
    (frozen/'source_sha256.json').write_text(json.dumps(source_hashes,indent=2)+'\n')
    env=runtime_environment(runtime,args.sdk_root,args.pythonpath)
    for key,folder in [('OPTIX_CACHE_PATH','optix'),('__GL_SHADER_DISK_CACHE_PATH','gl-shaders')]:
        path=runtime/folder;path.mkdir(parents=True,exist_ok=True);env[key]=str(path)
    env['CUDA_VISIBLE_DEVICES']=args.gpu
    icd=Path('/etc/vulkan/icd.d/nvidia_icd.json')
    if not icd.is_file(): raise ValueError('Explicit native NVIDIA Vulkan ICD is missing')
    env['VK_ICD_FILENAMES']=str(icd)
    env['VK_DRIVER_FILES']=str(icd)
    env['PYTHONPATH']=os.pathsep.join([str(frozen/'repo'),
                                     *[str(p) for p in args.pythonpath]])
    command=[str(args.python),str(frozen/'repo/packages/sim2real/native/physical_bootstrap.py'),
        '--headless','--enable_cameras','--device','cpu','--duration',str(args.duration),
        '--source-blend-sha256',args.source_blend_sha256,
        '--collision-dir',str(args.physical_scene/'collision_usd')]
    for key in ('assets','out','task','physical_scene','grasp_plan','rug_contact_contract','payload_screen'):
        command.extend(['--'+key.replace('_','-'),str(getattr(args,key))])
    started=time.monotonic()
    with args.out.with_suffix('.log').open('x') as log:
        child=subprocess.Popen(command,cwd=args.sdk_root,env=env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        code,timed_out=wait_owned_process(child,args.timeout)
    receipt=dict(command=command,child_exit_code=code,timed_out=timed_out,source_sha256=source_hashes,
        cache_environment={k:env[k] for k in ('OPTIX_CACHE_PATH','__GL_SHADER_DISK_CACHE_PATH','VK_ICD_FILENAMES','CUDA_VISIBLE_DEVICES')},
        wall_elapsed_s=time.monotonic()-started,whole_task_acceptance=False)
    args.out.with_name(args.out.name+'_invocation.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(json.dumps(receipt))
    return code


if __name__=='__main__': raise SystemExit(main())
