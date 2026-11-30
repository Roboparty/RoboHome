"""Measure fresh support and lower-body geometry for a new cabinet pool."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT/'scripts/internal/scene_generation/real_assets'


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    Path(path).write_text(json.dumps(value, indent=2)+'\n')


def _robust_projection_union(parts):
    """Return (geometry, fallback), preserving successful unions byte for byte.

    Only a GEOS failure enables repairs. A fallback must have positive area;
    otherwise retain the original error instead of emitting an empty obstacle.
    """
    import shapely
    from shapely.geometry import MultiPoint
    from shapely.ops import unary_union
    try:
        from shapely.errors import GEOSException
    except ImportError:  # Shapely 1.x has no GEOSException base class.
        from shapely.errors import TopologicalError as GEOSException

    parts = list(parts)
    hulls = [MultiPoint(points).convex_hull for points in parts]
    try:
        return unary_union(hulls), None
    except GEOSException as original_error:
        for fallback in ('make_valid', 'set_precision'):
            try:
                repair = getattr(shapely, fallback, None)
                if repair is None:
                    repaired = [hull.buffer(0) for hull in hulls]
                elif fallback == 'set_precision':
                    repaired = [repair(hull, 1e-6) for hull in hulls]
                else:
                    repaired = [repair(hull) for hull in hulls]
                geometry = unary_union([
                    hull for hull in repaired if not hull.is_empty and hull.area > 0
                ])
                if not geometry.is_empty and geometry.area > 0:
                    return geometry, fallback
            except GEOSException:
                continue

        # Use all original points, including parts discarded during repairs.
        try:
            geometry = MultiPoint([point for points in parts for point in points]).convex_hull
            if not geometry.is_empty and geometry.area > 0:
                return geometry, 'global_hull'
        except GEOSException:
            pass
        raise original_error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--pool', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--candidate-config', type=Path)
    args = parser.parse_args()
    config = read(args.config)
    receipt = read(args.pool.with_suffix('.receipt.json'))
    assert sha(args.pool) == receipt['sha256']
    args.out.mkdir(exist_ok=False)
    with sqlite3.connect(args.pool.resolve().as_uri()+'?mode=ro', uri=True) as db:
        rows = [json.loads(row[0]) for row in db.execute('SELECT candidate_json FROM candidates ORDER BY candidate_key')]
    write(args.out/'candidates.json', rows)
    env = dict(os.environ)
    env['RHG_PRESERVE_ASSET_MATERIALS'] = '1'

    def run(label, script, arguments):
        with (args.out/(label+'.log')).open('x') as log:
            subprocess.run([config['blender'], '-b', '-t', '4', '--python-exit-code', '1',
                '--python', str(script), '--', *map(str, arguments)], cwd=ROOT, env=env,
                stdout=log, stderr=subprocess.STDOUT, check=True)

    run('floor', CODE/'probe_floor_body_geometry.py',
        ['--input', args.out/'candidates.json', '--out', args.out/'floor.json'])
    floor = read(args.out/'floor.json')
    assert not floor['failures'] and len(floor['records']) == len(rows)
    run('surfaces', ROOT/'scripts/capture_pool_surfaces.py',
        ['--pool', args.pool, '--out', args.out/'surfaces.json'])
    surfaces = read(args.out/'surfaces.json') if (args.out/'surfaces.json').exists() else {'records':{}, 'failures':[]}
    assert not surfaces['failures']
    obstacle_rows = []
    for candidate in rows:
        surface = surfaces['records'].get(candidate['pool_candidate_key'])
        if not surface:
            continue
        minimum = max(.05, candidate['dimensions_m'][0]*candidate['dimensions_m'][1]*.10)
        planes = [plane for plane in surface['upward_planes'] if plane['area_m2'] >= minimum]
        if not planes:
            raise ValueError('No substantial support plane for '+candidate['asset_id'])
        obstacle_rows.append(dict(candidate, _support_plane_m=max(p['height_m'] for p in planes),
            _source_plane_evidence=dict(path=str(args.out/'surfaces.json'),sha256=sha(args.out/'surfaces.json'))))
    obstacle_ref = None
    if obstacle_rows:
        write(args.out/'obstacle_inputs.json', obstacle_rows)
        run('obstacles', CODE/'probe_support_obstacles.py',
            ['--input', args.out/'obstacle_inputs.json', '--out', args.out/'obstacle_parts.json'])
        parts = read(args.out/'obstacle_parts.json')
        assert not parts['failures'] and len(parts['records']) == len(obstacle_rows)
        projected = copy.deepcopy(parts)
        projected['schema'] = 'rhg.support_obstacle_projections.v1'
        projected['projection_compiler_sha256'] = sha(__file__)
        projected['input_parts'] = dict(path=str(args.out/'obstacle_parts.json'),sha256=sha(args.out/'obstacle_parts.json'))
        for value in projected['records'].values():
            geometry, fallback = _robust_projection_union(value.pop('projection_parts_xy_m'))
            value.update(projection_wkb_hex=geometry.wkb_hex, projection_area_m2=geometry.area,
                         convexified_across_parts=fallback == 'global_hull')
            if fallback is not None:
                value['projection_union_fallback'] = fallback
        write(args.out/'obstacles.json', projected)
        obstacle_ref = dict(path=str(args.out/'obstacles.json'),sha256=sha(args.out/'obstacles.json'))
    surface_index = read(config['prepared_support_surfaces'])
    assert surface_index['schema'] == 'rhg.prepared_support_surfaces.v1'
    if surfaces['records']:
        surface_index['sources'].append(dict(path=str(args.out/'surfaces.json'),sha256=sha(args.out/'surfaces.json')))
    write(args.out/'prepared_support_surfaces.json', surface_index)
    floor_index = read(config['prepared_floor_body_geometry'])
    floor_index['sources'].append(dict(path=str(args.out/'floor.json'),sha256=sha(args.out/'floor.json')))
    if obstacle_ref:
        floor_index['support_obstacle_sources'].append(obstacle_ref)
    write(args.out/'prepared_floor_body_geometry.json', floor_index)
    changes = dict(prepared_support_surfaces=str(args.out/'prepared_support_surfaces.json'),
                   prepared_floor_body_geometry=str(args.out/'prepared_floor_body_geometry.json'))
    if args.candidate_config:
        candidate = read(args.candidate_config)
        candidate.update(changes)
        write(args.candidate_config, candidate)
    write(args.out/'receipt.json', dict(passed=True, pool_sha256=receipt['sha256'],
        floor_candidates=len(rows), support_candidates=len(surfaces['records']),
        support_obstacle_candidates=len(obstacle_rows), previous_indexes_preserved=True, configuration=changes))
    print(json.dumps(read(args.out/'receipt.json')), flush=True)


if __name__ == '__main__':
    main()
