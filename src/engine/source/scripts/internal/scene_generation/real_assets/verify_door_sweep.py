"""Complete one-degree door sweep, including every fitting and fixed solid."""
import argparse
from collections import Counter, defaultdict
import gzip
import json
import math
from pathlib import Path
import sys


def _bounds(points):
    return [[min(v[i] for v in points) for i in range(3)],
            [max(v[i] for v in points) for i in range(3)]]


def _overlap(a, b):
    return all(min(a[1][i], b[1][i]) >= max(a[0][i], b[0][i])-1e-7 for i in range(3))


def mesh_record(name, points, triangles):
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    points = [Vector(p) for p in points]; triangles = [tuple(t) for t in triangles]
    if not points or not triangles:
        raise ValueError('Missing collision mesh '+name)
    # Weld only for topology classification; collision coordinates are untouched.
    keys = [tuple(round(float(x), 8) for x in p) for p in points]
    owners = {}; parents = list(range(len(triangles)))
    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]; i = parents[i]
        return i
    for index, face in enumerate(triangles):
        for vertex in face:
            key = keys[vertex]
            if key in owners:
                parents[root(index)] = root(owners[key])
            else:
                owners[key] = index
    groups = defaultdict(list)
    for index, face in enumerate(triangles):
        groups[root(index)].append(face)
    components = []
    for faces in groups.values():
        edges = Counter()
        for face in faces:
            for a, b in zip(face, face[1:]+face[:1]):
                edges[tuple(sorted((keys[a], keys[b])))] += 1
        vertices = sorted({i for face in faces for i in face})
        components.append(dict(closed=all(count == 2 for count in edges.values()),
            bbox=_bounds([points[i] for i in vertices]),
            triangles=[tuple(points[i] for i in face) for face in faces],
            tree=BVHTree.FromPolygons(points, faces, all_triangles=True)))
    return dict(name=name, points=points, triangles=triangles, bbox=_bounds(points),
        tree=BVHTree.FromPolygons(points, triangles, all_triangles=True), components=components)


def _inside_component(point, component):
    from mathutils import Vector
    bbox = component['bbox']
    if any(point[i] < bbox[0][i]-1e-7 or point[i] > bbox[1][i]+1e-7 for i in range(3)):
        return False
    if not component['closed']:
        return None
    decisions = []
    for direction in ((.811,.317,.491), (-.237,.907,.345), (.419,-.281,.864)):
        direction = Vector(direction).normalized(); origin = point.copy(); hits = 0
        for _ in range(256):
            hit, _, _, distance = component['tree'].ray_cast(origin, direction)
            if hit is None:
                decisions.append(bool(hits % 2)); break
            if hits == 0 and distance < 1e-7:
                decisions.append(False); break
            hits += 1; origin = hit+direction*1e-5
        else:
            return None
    if len(set(decisions)) == 1:
        return decisions[0]
    # Thin knuckles can produce conflicting float32 ray crossings. For a
    # closed component, solid angle independently distinguishes containment.
    angles = []
    for triangle in component['triangles']:
        a,b,c = [p-point for p in triangle]
        la,lb,lc = a.length,b.length,c.length
        if min(la,lb,lc) < 1e-7:
            return False
        angles.append(2*math.atan2(a.dot(b.cross(c)),
            la*lb*lc+a.dot(b)*lc+b.dot(c)*la+c.dot(a)*lb))
    angle = abs(math.fsum(angles))
    if angle < .001:
        return False
    if abs(angle-4*math.pi) < .001:
        return True
    return None


def _inside(point, mesh):
    unknown = False
    for component in mesh['components']:
        value = _inside_component(point, component)
        if value is True:
            return True
        unknown |= value is None
    return None if unknown else False


def mesh_collision(a, b):
    if not _overlap(a['bbox'], b['bbox']):
        return dict(status='clear')
    intersections = a['tree'].overlap(b['tree'])
    if intersections:
        return dict(status='collision', reason='triangle_intersection', triangle_pairs=len(intersections))
    unknown = False
    for points, other in ((a['points'], b), (b['points'], a)):
        for point in points:
            value = _inside(point, other)
            if value is True:
                return dict(status='collision', reason='closed_mesh_containment')
            unknown |= value is None
    return dict(status='unknown', reason='containment_not_reliable') if unknown else dict(status='clear')


def evaluate_payload(data):
    from mathutils import Matrix, Vector
    lookup = {d['door_id']:d for d in data['doors']}
    objects = data['objects']; world = {}
    for obj in objects:
        points = obj['points']
        if obj.get('door_id'):
            door = lookup[obj['door_id']]
            rotation = Matrix.Rotation(math.radians(door['authored_yaw_deg']), 3, 'Z')
            origin = Vector(door['hinge_xyz_m'])
            points = [rotation@Vector(p)+origin for p in points]
        world[obj['name']] = mesh_record(obj['name'], points, obj['triangles'])
    results = []
    for door in data['doors']:
        moving = [obj for obj in objects if obj.get('door_id') == door['door_id']]
        expected = set(door['moving_objects']); actual = {obj['name'] for obj in moving}
        failures = []; unknowns = []
        if expected != actual or not moving or door['leaf'] not in actual:
            unknowns.append(dict(reason='incomplete_moving_mesh_coverage', missing=sorted(expected-actual),
                                 unexpected=sorted(actual-expected)))
        if door.get('limits_deg') != [0.,90.]:
            unknowns.append(dict(reason='unsupported_joint_limits', limits_deg=door.get('limits_deg')))
        static = [mesh for name, mesh in world.items() if name not in actual]
        fixed_prefixes = ('door_frame__'+door['door_id']+'__', 'door_hinge_pin__'+door['door_id'],
                          'door_hinge_plate__'+door['door_id']+'__',
                          'door_hinge_continuous_bridge__'+door['door_id']+'__')
        installation_parts = [mesh for mesh in static if mesh['name'].startswith(fixed_prefixes)]
        structural_walls = [mesh for mesh in static if mesh['name'].startswith('wall__')]
        for part in installation_parts:
            for wall in structural_walls:
                check = mesh_collision(part,wall)
                if check['status'] != 'clear':
                    event = dict(phase='fixed_installation',angle_deg=None,moving=part['name'],obstacle=wall['name'],**check)
                    (unknowns if check['status'] == 'unknown' else failures).append(event)
        origin = Vector(door['hinge_xyz_m'])
        for angle in range(91):
            rotation = Matrix.Rotation(math.radians(door['closed_yaw_deg']+door['opening_sign']*angle),3,'Z')
            for obj in moving:
                points = [rotation@Vector(p)+origin for p in obj['points']]
                mesh = mesh_record(obj['name'], points, obj['triangles'])
                for obstacle in static:
                    check = mesh_collision(mesh, obstacle)
                    if check['status'] == 'clear':
                        continue
                    event = dict(angle_deg=angle, moving=obj['name'], obstacle=obstacle['name'], **check)
                    (unknowns if check['status'] == 'unknown' else failures).append(event)
        results.append(dict(door_id=door['door_id'], passed=not failures and not unknowns,
            failures=failures, unknowns=unknowns, moving_objects=sorted(actual),
            moving_object_denominator=len(moving), static_mesh_denominator=len(static), tested_angles=91))
        results[-1]['fixed_installation_objects'] = sorted(mesh['name'] for mesh in installation_parts)
        results[-1]['fixed_installation_passed'] = not any(event.get('phase') == 'fixed_installation' for event in failures+unknowns)
        results[-1]['fixed_frame_objects'] = sorted(o['name'] for o in static if o['name'].startswith('door_frame__'))
        results[-1]['fixed_hinge_objects'] = sorted(o['name'] for o in static if o['name'].startswith(
            ('door_hinge_pin__','door_hinge_plate__','door_hinge_continuous_bridge__')))
    return dict(schema='rhg.door_mesh_sweep.v1', passed=bool(results) and all(r['passed'] for r in results),
        doors=results, door_denominator=len(results), angle_step_deg=1,
        source_blend_sha256=data['blend_sha256'],
        scope='fixed door frames and hinge hardware against structural walls; all moving parts against all fixed meshes and other doors at authored poses; no hinge/end ignore bands',
        physics_qualified=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    with gzip.open(args.input, 'rt') as source:
        report = evaluate_payload(json.load(source))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2))
    print(json.dumps(dict(passed=report['passed'], doors=[dict(id=d['door_id'],
        failures=len(d['failures']), unknowns=len(d['unknowns']), first=d['failures'][:2]) for d in report['doors']])))
    if not report['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
