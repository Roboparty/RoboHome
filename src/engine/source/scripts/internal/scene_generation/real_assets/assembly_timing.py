"""Exclusive assembly phases, with nested calls reported separately."""
import time
import os
import shutil
import tempfile
from pathlib import Path


def publish_saved_blend(target, save, *, timing=None, work_root=None):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Keep temporary scene saves on the selected output volume.
    work_root = Path(work_root) if work_root is not None else Path(os.environ.get('RHG_TMP_ROOT',str(target.parent/'_save_work')))
    work_root.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='rhg_scene_save_', dir=work_root) as directory:
        work_file = Path(directory)/target.name
        if timing is not None:
            timing.phase('local_blend_save')
        save(work_file)
        if not work_file.is_file() or work_file.stat().st_size == 0:
            raise ValueError('Saved blend is absent or empty')
        size = work_file.stat().st_size
        if timing is not None:
            timing.phase('delivery_copy')
        fd, temporary = tempfile.mkstemp(prefix='.'+target.name+'.', suffix='.part', dir=target.parent)
        temporary = Path(temporary)
        try:
            with os.fdopen(fd, 'wb') as destination, work_file.open('rb') as source:
                shutil.copyfileobj(source, destination, length=4*1024*1024)
                destination.flush()
                os.fsync(destination.fileno())
                os.fchmod(destination.fileno(), work_file.stat().st_mode & 0o777)
            if temporary.stat().st_size != size:
                raise ValueError('Blend delivery size differs from local save')
            if timing is not None:
                timing.phase('delivery_publish')
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return {'target_path':str(target), 'size_bytes':size, 'atomic_publication':True,
            'save_work_root':str(work_root),'save_scope':'job_private_temporary_directory',
            'temporary_files_removed':True}


class AssemblyTiming:
    def __init__(self,clock=time.monotonic):
        self.clock = clock
        self.started = self.last = clock()
        self.active = 'setup'
        self.totals = {}
        self.nested = {}

    def phase(self,name):
        now = self.clock()
        self.totals[self.active] = self.totals.get(self.active,0)+(now-self.last)
        self.active,self.last = name,now

    def call(self,name,function,*args,**kwargs):
        started = self.clock()
        try:
            return function(*args,**kwargs)
        finally:
            record = self.nested.setdefault(name,{'count':0,'elapsed_s':0})
            record['count'] += 1
            record['elapsed_s'] += self.clock()-started

    def snapshot(self):
        now = self.clock()
        phases = dict(self.totals)
        phases[self.active] = phases.get(self.active,0)+now-self.last
        return {'schema':'rhg.assembly_timing.v1','elapsed_s':round(now-self.started,6),
                'phase_seconds':{name:round(value,6) for name,value in phases.items()},
                'nested_calls':{name:{'count':row['count'],'elapsed_s':round(row['elapsed_s'],6)} for name,row in self.nested.items()},
                'nested_calls_included_in_phase_totals':True,
                'untimed_overhead_s':round(now-self.started-sum(phases.values()),6)}
