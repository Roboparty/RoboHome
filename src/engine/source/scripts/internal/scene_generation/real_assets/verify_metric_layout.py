"""Formal post-save gate for immutable metric poses and bounded Z derivations."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from metric_layout_freeze import verify_frozen


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scene',required=True,type=Path)
    values=sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else sys.argv[1:]
    args=parser.parse_args(values)
    import bpy
    result=verify_frozen(args.scene,blender=bpy.app.binary_path)
    print(json.dumps({'passed':result['passed'],'failures':result['failures']}),flush=True)
    return 0 if result['passed'] is True else 1


if __name__=='__main__':
    raise SystemExit(main())
