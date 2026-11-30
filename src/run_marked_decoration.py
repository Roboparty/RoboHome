"""Apply the saved-house decoration configuration through Blender."""
import argparse,os,subprocess
from pathlib import Path

ROOT=Path(__file__).resolve().parent
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--blender',default=os.environ.get('RHG_BLENDER'),required=not os.environ.get('RHG_BLENDER'))
    p.add_argument('--tree',type=Path,default=ROOT)
    p.add_argument('--scene',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--config',type=Path,default=ROOT/'marked_decoration.json')
    a=p.parse_args()
    return subprocess.run([a.blender,'-b','--python-exit-code','1','--python',str(a.tree/'decorate_saved_scene.py'),
        '--','--tree',str(a.tree),'--scene',str(a.scene),'--output',str(a.output),'--config',str(a.config)],check=False).returncode
if __name__=='__main__':raise SystemExit(main())
