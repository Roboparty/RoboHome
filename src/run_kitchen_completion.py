"""Run the bounded kitchen completion stage on an existing saved home."""
import argparse
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent


def build_command(blender, tree, scene, output, catalog):
    return [str(blender),'--background','--python-exit-code','1','--python',
            str(Path(tree)/'complete_kitchen_scene.py'),'--','--tree',str(tree),
            '--scene',str(scene),'--output',str(output),'--catalog',str(catalog)]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--blender',default=os.environ.get('RHG_BLENDER'))
    parser.add_argument('--tree',type=Path,default=ROOT)
    parser.add_argument('--scene',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--catalog',type=Path,default=ROOT/'kitchen_completion_catalog.json')
    parser.add_argument('--render',action='store_true')
    args=parser.parse_args()
    if not args.blender:parser.error('--blender or RHG_BLENDER required')
    from kitchen_completion_assets import load_catalog
    load_catalog(args.catalog)
    command=build_command(args.blender,args.tree,args.scene,args.output,args.catalog)
    code=subprocess.run(command,check=False).returncode
    if code==0 and args.render:
        code=subprocess.run([str(args.blender),'--background','--python-exit-code','1','--python',
            str(args.tree/'render_kitchen_scene.py'),'--','--tree',str(args.tree),
            '--scene',str(args.output),'--output',str(args.output.parent/'renders')],check=False).returncode
    return code


if __name__=='__main__':raise SystemExit(main())
