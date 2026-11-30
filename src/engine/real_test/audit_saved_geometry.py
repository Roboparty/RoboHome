"""Read-only geometry audit of a real saved scene using this fused source."""
import argparse
import json
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from geometry_validation import validate_generated_scene
from run_chain import base_identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--blender', required=True)
    parser.add_argument('--timeout-s', type=float, default=420)
    args = parser.parse_args()
    if not base_identity()['passed']:
        raise ValueError('Fused source inventory differs')
    result = validate_generated_scene(dict(geometry_validation=dict(enabled=True,
        blender=args.blender, timeout_s=args.timeout_s)), args.manifest, args.output,
        timeout_s=args.timeout_s)
    print(json.dumps({key: result.get(key) for key in ('status', 'complete',
        'geometry_passed', 'elapsed_s', 'error', 'inputs_unchanged')}))
    return 0 if result['geometry_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
