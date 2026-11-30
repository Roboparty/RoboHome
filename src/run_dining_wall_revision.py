"""Apply the approved table/chair wall placement to a saved connected house."""
import argparse,os,subprocess
from pathlib import Path

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--tree',type=Path,default=Path(__file__).resolve().parent)
    p.add_argument('--blender',default=os.environ.get('RHG_BLENDER'))
    for key in ('scene','output'):p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--render',action='store_true')
    a=p.parse_args()
    if not a.blender:p.error('--blender or RHG_BLENDER required')
    def run(script,*args):
        subprocess.run([a.blender,'--background','--python-exit-code','1','--python',str(a.tree/script),
            '--','--tree',str(a.tree),*map(str,args)],check=True)
    run('revise_dining_group.py','--scene',a.scene,'--output',a.output)
    if a.render:run('render_connection_revision.py','--scene',a.output,'--output',a.output.parent/'dining_render','--view','living')
    return 0

if __name__=='__main__':raise SystemExit(main())
