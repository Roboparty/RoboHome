"""Compare saved box geometry with exact solid intersection, without waiving overlap."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    from geometry_validation import _mesh, solid_backend
    import numpy as np
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--measurements', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    value = json.loads(args.measurements.read_text())
    backend = solid_backend()
    rows = []
    for pair in value['pairs']:
        solids = [_mesh(mesh, backend, np)[2] for mesh in pair['meshes']]
        overlap = solids[0] ^ solids[1]
        if overlap.status() != backend.Error.NoError:
            raise RuntimeError('Calibration intersection failed')
        expected = max(0., pair['measured_signed_overlap_m'])
        rows.append({key: pair[key] for key in ('intended_signed_overlap_m',
            'measured_signed_overlap_m', 'world_offset_m')} | dict(
            overlap_volume_m3=overlap.volume(),
            coordinate_error_m=pair['measured_signed_overlap_m']-pair['intended_signed_overlap_m'],
            volume_error_m3=overlap.volume()-expected))
    result = dict(schema='rhg.solid-contact-calibration.v1', rows=rows,
        measurements_sha256=hashlib.sha256(args.measurements.read_bytes()).hexdigest(),
        maximum_coordinate_error_m=max(abs(row['coordinate_error_m']) for row in rows),
        maximum_volume_error_m3=max(abs(row['volume_error_m3']) for row in rows),
        universal_penetration_allowance_m=0.,
        scope='box_fixture_precision_only_not_a_bound_for_all_scene_meshes')
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')
    print(json.dumps({key: item for key, item in result.items() if key != 'rows'}))


if __name__ == '__main__':
    main()
