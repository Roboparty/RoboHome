"""Isolate native rendered execution caches before loading the SDK."""
import os
from pathlib import Path
import runpy
import sys
from isaacsim import SimulationApp

root=Path(os.environ['RHG_ISAAC_INVOCATION_ROOT'])
script=Path(__file__).with_name('run_physical_task.py')
SimulationApp.DEFAULT_LAUNCHER_CONFIG['extra_args']=[
    '--portable-root',str(root/'kit'),f'--/UJITSO/datastore/localCachePath={root}/derived-cache',
    f'--/log/file={root}/kit.log','--/app/settings/persistent=false','--/app/settings/loadUserConfig=false',
    '--/renderer/multiGpu/enabled=false']
SimulationApp.DEFAULT_LAUNCHER_CONFIG['active_gpu']=0
SimulationApp.DEFAULT_LAUNCHER_CONFIG['multi_gpu']=False
SimulationApp.DEFAULT_LAUNCHER_CONFIG['physics_gpu']=-1
sys.argv=[str(script),*sys.argv[1:]]
sys.path.insert(0,str(script.parent))
runpy.run_path(str(script),run_name='__main__')
