"""Install in a fresh diagnostic copy and sweep every moving mesh against solids.

This is a geometric diagnostic, never a PhysX or delivered-scene certificate.
Run inside Blender; the input must be an unrigged native layout scene.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

CODE = Path(__file__).resolve().parents[1]/'source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(CODE))
sys.path.insert(0, str(CODE.parent))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def world_points(obj):
    return [obj.matrix_world@v.co for v in obj.data.vertices]


def bounds(points):
    return [[min(v[i] for v in points) for i in range(3)],
            [max(v[i] for v in points) for i in range(3)]]


def intersects(a, b):
    return all(min(a[1][i], b[1][i])-max(a[0][i], b[0][i]) > 1e-6 for i in range(3))


def inside(point, tree):
    from mathutils import Vector
    for direction in ((.811, .317, .491), (-.237, .907, .345), (.419, -.281, .864)):
        direction = Vector(direction).normalized(); origin = point.copy(); hits = 0
        for _ in range(256):
            hit, _, _, distance = tree.ray_cast(origin, direction)
            if hit is None:
                break
            if hits == 0 and distance < 1e-6:
                return False
            hits += 1; origin = hit+direction*1e-5
        else:
            raise ValueError('Containment ray exceeded bound')
        if hits % 2 == 0:
            return False
    return True


def snapshot(bpy):
    data = []
    for obj in bpy.context.scene.objects:
        if obj.name.startswith(('door_leaf__', 'door_handle__', 'door_hinge_', 'door_leaf_hinge_strap__', 'door_frame_mount__', 'door_frame__')):
            continue
        record = dict(name=obj.name, type=obj.type, matrix=[list(row) for row in obj.matrix_world])
        if obj.type == 'MESH':
            record.update(vertices=[list(p) for p in world_points(obj)],
                          faces=[list(p.vertices) for p in obj.data.polygons],
                          materials=[m.name if m else None for m in obj.data.materials])
        if obj.type == 'LIGHT':
            record.update(energy=obj.data.energy, color=list(obj.data.color), light_type=obj.data.type)
        if obj.type == 'CAMERA':
            record.update(lens=obj.data.lens, clip_start=obj.data.clip_start, clip_end=obj.data.clip_end)
        data.append(record)
    return hashlib.sha256(json.dumps(sorted(data, key=lambda r:r['name']), sort_keys=True).encode()).hexdigest()


def main():
    import bpy
    from mathutils.bvhtree import BVHTree
    import door_kinematics
    import door_design
    parser = argparse.ArgumentParser()
    parser.add_argument('--scene', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--structural-finish-policy', choices=('legacy', 'pbr_floor_v1'), default='legacy')
    parser.add_argument('--restore-doorway-projection', action='store_true')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    if args.output.exists():
        raise ValueError('Diagnostic output must be fresh')
    manifest_path = args.scene/'composition_manifest.runtime.json'
    manifest = json.loads(manifest_path.read_text())
    original_plan_sha256 = hashlib.sha256(json.dumps(manifest['floor_plan'],sort_keys=True).encode()).hexdigest()
    blend = args.scene/(manifest['scene_id']+'.blend')
    before = dict(blend_sha256=digest(blend), manifest_sha256=digest(manifest_path))
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    def geometry_signature(obj):
        return hashlib.sha256(json.dumps([list(p) for p in world_points(obj)]).encode()).hexdigest()
    from structural_finish_correction import apply as apply_finish
    finish = apply_finish(bpy, args.structural_finish_policy, geometry_signature, manifest['floor_plan'])
    projection = None; floor_support = None
    if args.restore_doorway_projection:
        from doorway_projection import restore_doorway_projections
        from portal_floor_support import apply_portal_floor_support
        projection = restore_doorway_projections(bpy, manifest['floor_plan'])
        def add_cube(name, center, dimensions, material, collection, custom):
            bpy.ops.mesh.primitive_cube_add(size=1, location=center)
            obj = bpy.context.object; obj.name = name; obj.dimensions = dimensions
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            if material:
                obj.data.materials.append(material)
            for key,value in custom.items():
                obj[key] = value
            return obj
        floor_support = apply_portal_floor_support(bpy, manifest, add_cube)
        manifest['doorway_projection'] = projection
        manifest['portal_floor_support'] = floor_support
    preserved_before = snapshot(bpy)
    try:
        receipt = door_kinematics.apply(bpy, manifest['floor_plan'])
    except door_kinematics.DoorInstallationFailure as error:
        args.output.mkdir(parents=True)
        (args.output/'no_feasible_installation.json').write_text(json.dumps(error.evidence, indent=2))
        failed_scene = args.output/'failed_scene'; failed_scene.mkdir()
        (failed_scene/manifest_path.name).write_bytes(manifest_path.read_bytes())
        bpy.ops.wm.save_as_mainfile(filepath=str(failed_scene/blend.name))
        if before != dict(blend_sha256=digest(blend), manifest_sha256=digest(manifest_path)):
            raise ValueError('Source bytes changed during failed diagnostic')
        raise
    preserved_after = snapshot(bpy)
    if preserved_after != preserved_before:
        raise ValueError('Non-door geometry, lights, cameras or material assignments changed')
    design = door_design.apply(bpy, manifest['floor_plan'], 'follow_home_v1', geometry_signature)
    args.output.mkdir(parents=True)
    scene_dir = args.output/'installed_scene'; scene_dir.mkdir()
    (scene_dir/manifest_path.name).write_text(json.dumps(manifest,indent=2))
    bpy.ops.wm.save_as_mainfile(filepath=str(scene_dir/blend.name))
    def mesh(obj):
        obj.data.calc_loop_triangles()
        points = world_points(obj)
        polygons = [tuple(t.vertices) for t in obj.data.loop_triangles]
        return points, bounds(points), BVHTree.FromPolygons(points, polygons, all_triangles=True)
    results = []
    for record in receipt['doors']:
        leaf = bpy.data.objects['door_leaf__'+record['door_id']]; rig = leaf.parent
        authored = rig.rotation_euler.z
        door = next(d for d in manifest['floor_plan']['doors'] if d['door_id'] == record['door_id'])
        axis = 0 if door['wall_orientation'] == 'H' else 1
        rig.rotation_euler.z = math.radians(record['closed_yaw_deg'])
        bpy.context.view_layer.update()
        closed_bounds = bounds(world_points(leaf))
        interval = sorted(door['door_interval_m'])
        gaps = dict(jamb_low_m=closed_bounds[0][axis]-interval[0],
                    jamb_high_m=interval[1]-closed_bounds[1][axis], floor_m=closed_bounds[0][2])
        soffit = bpy.data.objects.get('wall__door_lintel__'+record['door_id']+'__structural_soffit_shadow')
        gaps['top_m'] = bounds(world_points(soffit))[0][2]-closed_bounds[1][2] if soffit else None
        rig.rotation_euler.z = authored; bpy.context.view_layer.update()
        moving = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH' and
                  (obj.name in record['moving_objects'] or obj.get('derived_from_door_leaf') == leaf.name)]
        moving_names = {obj.name for obj in moving}
        static = [(obj, *mesh(obj)) for obj in bpy.context.scene.objects
                  if obj.type == 'MESH' and obj.name not in moving_names and len(obj.data.vertices)
                  and obj.get('kind') != 'door_swing_keepout_v9' and not obj.get('delivery_visual_only')]
        failures = []
        for angle in range(91):
            rig.rotation_euler.z = math.radians(record['closed_yaw_deg']+record['opening_sign']*angle)
            bpy.context.view_layer.update()
            for obj in moving:
                points, bbox, tree = mesh(obj)
                for obstacle, obstacle_points, obstacle_bbox, obstacle_tree in static:
                    if not intersects(bbox, obstacle_bbox):
                        continue
                    overlaps = tree.overlap(obstacle_tree)
                    contained = False
                    if not overlaps:
                        contained = any(inside(p, obstacle_tree) for p in points)
                        if not contained:
                            contained = any(inside(p, tree) for p in obstacle_points)
                    if overlaps or contained:
                        failures.append(dict(angle_deg=angle, moving=obj.name, obstacle=obstacle.name,
                            triangle_intersections=len(overlaps), containment=contained))
        rig.rotation_euler.z = authored; bpy.context.view_layer.update()
        results.append(dict(door_id=record['door_id'], geometric_sweep_passed=not failures,
            measured_closed_installation_gaps=gaps, closed_leaf_bbox_m=closed_bounds,
            moving_objects=sorted(moving_names), static_mesh_count=len(static), failures=failures))
        print(json.dumps(dict(door_id=record['door_id'], collisions=len(failures), first=failures[:3])), flush=True)
    unchanged = before == dict(blend_sha256=digest(blend), manifest_sha256=digest(manifest_path))
    report = dict(schema='rhg.door_installation_sweep.v1', source_scene=str(args.scene), **before,
        source_unchanged=unchanged, source_scene_role='immutable original native layout; diagnostic copy only',
        original_plan_sha256=original_plan_sha256,
        original_plan_unchanged=original_plan_sha256 == hashlib.sha256(json.dumps(manifest['floor_plan'],sort_keys=True).encode()).hexdigest(),
        preservation_scope='after authorized doorway Boolean cuts, floor bridge additions and declared structural finish policy; subsequent door installation preserves all other scene objects',
        post_authorized_changes_scene_sha256_before=preserved_before,
        post_authorized_changes_scene_sha256_after=preserved_after,
        door_installation_preserved_post_correction_scene=preserved_before == preserved_after,
        installed_blend=str(scene_dir/blend.name), installed_blend_sha256=digest(scene_dir/blend.name),
        installation=receipt, structural_finish=finish, design=design, doors=results, angle_step_deg=1,
        doorway_projection=projection, portal_floor_support=floor_support,
        geometric_sweep_passed=all(r['geometric_sweep_passed'] for r in results), physical_qualified=False,
        collision_scope='every moving leaf, panel and fitting against all other solid meshes including fixed hinges',
        qualification='geometric diagnostic only; actual PhysX joint cycles still required')
    (args.output/'door_installation_sweep.json').write_text(json.dumps(report, indent=2))
    if not unchanged:
        raise ValueError('Source bytes changed')


if __name__ == '__main__':
    main()
