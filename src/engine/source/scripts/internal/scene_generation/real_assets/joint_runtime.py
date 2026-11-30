"""Versioned joint-layout dependencies outside the immutable asset bundle."""
import hashlib
import json
from pathlib import Path
import subprocess
from stage_checkpoint import subprocess_timeout

DEPENDENCIES={'numpy':'2.2.6','shapely':'2.1.2'}


def ensure_joint_python(base_python,state):
    import fcntl
    identity={'base_python':str(base_python),'dependencies':DEPENDENCIES}
    key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()[:16]
    root=Path(state)/('joint-python-'+key)
    root.parent.mkdir(parents=True,exist_ok=True)
    with (root.parent/(root.name+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        owner=root/'rhg-runtime-owner.json';receipt=root/'rhg-runtime-receipt.json'
        if root.exists() and not owner.is_file():
            raise ValueError('Refusing to modify an unowned runtime directory: '+str(root))
        root.mkdir(exist_ok=True)
        if owner.exists() and json.loads(owner.read_text())!=identity:
            raise ValueError('Private runtime identity differs')
        owner.write_text(json.dumps(identity,indent=2))
        python=root/'bin/python'
        probe='import importlib.metadata as m,json; print(json.dumps({k:m.version(k) for k in ("Pillow","numpy","shapely")}))'
        if python.is_file() and receipt.is_file():
            checked=subprocess.run([str(python),'-c',probe],capture_output=True,text=True,
                                   timeout=subprocess_timeout('RHG_JOINT_PROBE_TIMEOUT_S'))
            if checked.returncode==0:
                versions=json.loads(checked.stdout)
                if all(versions.get(k)==v for k,v in DEPENDENCIES.items()) and versions.get('Pillow')=='12.3.0':
                    return str(python)
        # Keep failed setup logs and the private directory for a bounded retry.
        with (root/'setup.log').open('a') as log:
            subprocess.run([str(base_python),'-m','venv','--system-site-packages',str(root)],
                           stdout=log,stderr=subprocess.STDOUT,check=True,
                           timeout=subprocess_timeout('RHG_JOINT_SETUP_TIMEOUT_S'))
            subprocess.run([str(python),'-m','pip','install','--disable-pip-version-check','--no-input',
                            '--no-cache-dir',*[k+'=='+v for k,v in DEPENDENCIES.items()]],
                           stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
        checked=subprocess.run([str(python),'-c',probe],capture_output=True,text=True,check=True,
                               timeout=subprocess_timeout('RHG_JOINT_PROBE_TIMEOUT_S'))
        versions=json.loads(checked.stdout)
        if any(versions.get(k)!=v for k,v in DEPENDENCIES.items()) or versions.get('Pillow')!='12.3.0':
            raise ValueError('Joint runtime dependency versions differ: '+str(versions))
        receipt.write_text(json.dumps({'identity':identity,'versions':versions,'bundle_modified':False},indent=2))
        return str(python)
