"""Reuse bounded SSH sessions for immutable scene inputs and result transfers."""
import contextlib
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import time


def ssh_options(config):
    key=repr((config.get('host'),config.get('port',22),config.get('identity_file'),config.get('known_hosts')))
    base=Path(tempfile.gettempdir()) if os.name=='posix' else Path(tempfile.gettempdir())
    folder=base/('rhg-scene-ssh-'+str(os.getuid() if hasattr(os,'getuid') else os.getpid())+'-'+hashlib.sha256(key.encode()).hexdigest()[:16])
    folder.mkdir(mode=0o700,exist_ok=True)
    assert not folder.is_symlink()
    if hasattr(os,'getuid'):assert folder.stat().st_uid==os.getuid()
    options=['-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=15',
             '-o','ControlMaster=auto','-o','ControlPersist=60','-o','ControlPath='+str(folder/'master'),
             '-o','ServerAliveInterval=15','-o','ServerAliveCountMax=3']
    if config.get('identity_file'):options+=['-i',config['identity_file']]
    if config.get('known_hosts'):options+=['-o','UserKnownHostsFile='+config['known_hosts']]
    return options


@contextlib.contextmanager
def slot(command):
    control=next((str(arg).split('=',1)[1] for arg in command if str(arg).startswith('ControlPath=')),None)
    if os.name!='posix' or command[0] not in ['ssh','scp'] or not control:
        yield
        return
    import fcntl
    deadline=time.monotonic()+900;handle=None
    while handle is None:
        for index in range(8):
            trial=(Path(control).parent/('session_'+str(index)+'.lock')).open('a')
            try:fcntl.flock(trial,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:trial.close();continue
            handle=trial;break
        if handle is None:
            if time.monotonic()>=deadline:raise TimeoutError('Task SSH session capacity remained occupied')
            time.sleep(.25)
    try:yield
    finally:handle.close()


def call(command,**kwargs):
    with slot(command):return subprocess.run(command,**kwargs)


def transfer(command,**kwargs):
    """Only retry idempotent directory creation and byte transfers, never physics execution."""
    for attempt in range(3):
        try:return call(command,**kwargs)
        except (subprocess.CalledProcessError,subprocess.TimeoutExpired):
            if attempt==2:raise
            time.sleep(2*(attempt+1))
