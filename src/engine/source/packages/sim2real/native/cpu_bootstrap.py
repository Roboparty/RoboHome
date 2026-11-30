"""Disable rendering and CUDA before starting a native CPU-only diagnostic."""
import os
from pathlib import Path
import runpy
import sys

from checked_runner import checked_script

script=checked_script(Path(sys.argv[1]))
if os.environ.get('CUDA_VISIBLE_DEVICES')!='':raise ValueError('CPU diagnostic requires hidden CUDA devices')
from isaacsim import SimulationApp

root=Path(os.environ['RHG_ISAAC_INVOCATION_ROOT'])
SimulationApp.DEFAULT_LAUNCHER_CONFIG['extra_args']=[
    '--portable-root',str(root/'kit'),f'--/UJITSO/datastore/localCachePath={root}/derived-cache',
    f'--/log/file={root}/kit.log','--/app/settings/persistent=false','--/app/settings/loadUserConfig=false',
    '--/app/renderer/enabled=false','--/renderer/enabled=false','--/app/window/enabled=false',
    '--/app/livestream/enabled=false','--/renderer/multiGpu/enabled=false']
SimulationApp.DEFAULT_LAUNCHER_CONFIG['active_cuda_gpus']=[]
SimulationApp.DEFAULT_LAUNCHER_CONFIG['multi_gpu']=False
SimulationApp.DEFAULT_LAUNCHER_CONFIG['physics_gpu']=-1
sys.argv=[str(script),*sys.argv[2:]];sys.path.insert(0,str(script.parent))
runpy.run_path(str(script),run_name='__main__')
