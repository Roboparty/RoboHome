"""Select an idle compatible worker without reserving or interrupting other work."""
from concurrent.futures import ThreadPoolExecutor
import copy
import subprocess
import threading
import time
import random
import json
import shlex
from scene_worker_transport import ssh_options,call

_lock=threading.Lock()
_snapshots={}


def _probe(worker):
    options=ssh_options(worker)
    try:
        resource_probe="import json,os,pathlib,subprocess; p=pathlib.Path("+repr(worker.get('work_root',worker['root']))+"); p=next(x for x in [p,*p.parents] if x.exists()); s=os.statvfs(p); print(json.dumps(dict(available_bytes=s.f_bavail*s.f_frsize,available_inodes=s.f_favail))); subprocess.run(['nvidia-smi','--query-gpu=index,memory.used,utilization.gpu,driver_version','--format=csv,noheader,nounits'],check=True)"
        result=call(['ssh',*options,'-p',str(worker.get('port',22)),worker['host'],
            shlex.join(['python3','-u','-c',resource_probe])],
            capture_output=True,text=True,timeout=20)
        idle=[]
        storage={}
        if result.returncode==0:
            lines=result.stdout.splitlines();storage=json.loads(lines[0])
            for line in lines[1:]:
                fields=[v.strip() for v in line.split(',')]
                if (len(fields)==4 and all(fields[i].isdigit() for i in range(3))
                        and int(fields[1])<128 and int(fields[2])<10 and fields[3].startswith('595.')):
                    idle.append(int(fields[0]))
        storage_ready=storage.get('available_bytes',0)>=20*1024**3 and storage.get('available_inodes',0)>=10000
        return dict(label=worker['label'],idle_gpus=idle if storage_ready else [],probe_exit_code=result.returncode,storage=storage,storage_ready=storage_ready)
    except (OSError,subprocess.TimeoutExpired,ValueError) as error:
        return dict(label=worker['label'],idle_gpus=[],probe_error=type(error).__name__)


def choose_worker(workers,preferred=None,wait_s=0):
    """Use a short-lived read-only snapshot; the worker performs the actual lease."""
    workers=[w for w in workers if w['label']!='H20-3']
    assert workers
    key=tuple((w['label'],w['host'],w.get('port',22)) for w in workers)
    deadline=time.monotonic()+wait_s
    while True:
        with _lock:
            snapshot=_snapshots.get(key)
            if snapshot is None or time.monotonic()-snapshot[0]>3:
                with ThreadPoolExecutor(max_workers=min(6,len(workers))) as pool:
                    rows=list(pool.map(_probe,workers))
                snapshot=(time.monotonic(),time.time(),rows);_snapshots[key]=snapshot
            rows=snapshot[2];capacity={r['label']:len(r['idle_gpus']) for r in rows}
            choices=[w for w in workers for _ in range(capacity[w['label']])]
            if choices:
                selected=next((w for w in choices if w['label']==preferred),None)
                if selected is None:selected=random.SystemRandom().choice(choices)
                selected=copy.deepcopy(selected)
                selected['pool_selection']=dict(snapshot_unix=snapshot[1],workers=rows,
                    selected_label=selected['label'],actual_gpu_lease_required=True)
                return selected
        if time.monotonic()>=deadline:return None
        time.sleep(min(5,max(0,deadline-time.monotonic())))


def resolve_scene_worker(config):
    if not config.get('candidate_workers'):return config
    selected=choose_worker(config['candidate_workers'],wait_s=750)
    if selected is None:raise RuntimeError('No idle compatible GPU across the scene worker pool within 750 seconds')
    result=dict(config);result.pop('candidate_workers',None);result.update(selected)
    return result
