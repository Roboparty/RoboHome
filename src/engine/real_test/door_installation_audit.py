"""Read actual saved door installation geometry without saving the scene."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

CODE = Path(__file__).resolve().parents[1]/'source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(CODE))


def main():
    import bpy
    from verify_door_sweep import mesh_record, mesh_collision
    parser = argparse.ArgumentParser()
    parser.add_argument('--scene', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    manifest = json.loads((args.scene / 'composition_manifest.runtime.json').read_text())
    blend = args.scene / (manifest['scene_id'] + '.blend')
    before = hashlib.sha256(blend.read_bytes()).hexdigest()
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    records = []
    for door in manifest['floor_plan']['doors']:
        did = door['door_id']
        objects = []
        for obj in bpy.context.scene.objects:
            if did not in obj.name:
                continue
            points = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices] if obj.type == 'MESH' else []
            objects.append(dict(name=obj.name, type=obj.type, parent=obj.parent.name if obj.parent else None,
                center_world=list(obj.matrix_world.translation),
                bbox_world=[[min(v[i] for v in points) for i in range(3)],
                            [max(v[i] for v in points) for i in range(3)]] if points else None,
                properties={k: obj[k].to_list() if hasattr(obj[k], 'to_list') else obj[k]
                            for k in obj.keys() if k != '_RNA_UI'}))
        axis = 0 if door['wall_orientation'] == 'H' else 1
        normal = 1 - axis
        near = []
        for obj in bpy.context.scene.objects:
            if obj.type != 'MESH' or not obj.name.startswith('wall__'):
                continue
            points = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
            lo = [min(v[i] for v in points) for i in range(3)]
            hi = [max(v[i] for v in points) for i in range(3)]
            if (lo[normal] <= door['wall_line_m'] + .25 and hi[normal] >= door['wall_line_m'] - .25
                    and hi[axis] >= min(door['door_interval_m']) - .1
                    and lo[axis] <= max(door['door_interval_m']) + .1):
                near.append(dict(name=obj.name, bbox_world=[lo, hi]))
        closed_readback = None
        closed_leaf_mesh = None
        leaf = bpy.data.objects.get('door_leaf__'+did)
        if leaf is not None and leaf.parent and 'hinge_closed_yaw_deg' in leaf:
            rig = leaf.parent; authored = rig.rotation_euler.z
            rig.rotation_euler.z = math.radians(leaf['hinge_closed_yaw_deg'])
            bpy.context.view_layer.update()
            points = [leaf.matrix_world@v.co for v in leaf.data.vertices]
            leaf.data.calc_loop_triangles()
            closed_leaf_mesh = mesh_record(leaf.name, points, [tuple(t.vertices) for t in leaf.data.loop_triangles])
            lo = [min(v[i] for v in points) for i in range(3)]
            hi = [max(v[i] for v in points) for i in range(3)]
            soffit = bpy.data.objects.get('wall__door_lintel__'+did+'__structural_soffit_shadow')
            top = min((soffit.matrix_world@v.co).z for v in soffit.data.vertices) if soffit else door['door_height_m']
            closed_readback = dict(bbox_world=[lo, hi],
                measured_gaps_m=dict(jamb_low=lo[axis]-min(door['door_interval_m']),
                    jamb_high=max(door['door_interval_m'])-hi[axis], floor=lo[2], top=top-hi[2]))
            rig.rotation_euler.z = authored; bpy.context.view_layer.update()
        pin = bpy.data.objects.get('door_hinge_pin__'+did)
        pin_segments = []
        if pin is not None:
            neighbors = {v.index: set() for v in pin.data.vertices}
            for edge in pin.data.edges:
                a, b = edge.vertices; neighbors[a].add(b); neighbors[b].add(a)
            unseen = set(neighbors)
            while unseen:
                stack = [unseen.pop()]; component = []
                while stack:
                    vertex = stack.pop(); component.append(vertex)
                    for other in neighbors[vertex] & unseen:
                        unseen.remove(other); stack.append(other)
                points = [pin.matrix_world@pin.data.vertices[i].co for i in component]
                pin_segments.append(dict(vertex_count=len(points),
                    bbox_world=[[min(v[i] for v in points) for i in range(3)],
                                [max(v[i] for v in points) for i in range(3)]]))
        frame_records = []
        wall_meshes = []
        for wall in bpy.context.scene.objects:
            if wall.type == 'MESH' and wall.name.startswith('wall__'):
                wall.data.calc_loop_triangles()
                wall_meshes.append(mesh_record(wall.name, [wall.matrix_world@v.co for v in wall.data.vertices],
                    [tuple(t.vertices) for t in wall.data.loop_triangles]))
        for obj in bpy.context.scene.objects:
            if obj.type != 'MESH' or not obj.name.startswith('door_frame__'+did+'__'):
                continue
            obj.data.calc_loop_triangles()
            frame = mesh_record(obj.name, [obj.matrix_world@v.co for v in obj.data.vertices],
                [tuple(t.vertices) for t in obj.data.loop_triangles])
            distance = min(w['tree'].find_nearest(p)[3] for w in wall_meshes for p in frame['points'])
            issues = [dict(obstacle=w['name'], **check) for w in wall_meshes
                      if (check := mesh_collision(frame,w))['status'] != 'clear']
            frame_records.append(dict(name=obj.name, mesh_type=obj.type, nearest_wall_gap_m=distance,
                wall_penetration_or_unknown=issues, passed=not issues and 0 <= distance <= .010001))
            if closed_leaf_mesh:
                leaf_gap = min(closed_leaf_mesh['tree'].find_nearest(p)[3] for p in frame['points'])
                leaf_gap = min(leaf_gap, min(frame['tree'].find_nearest(p)[3] for p in closed_leaf_mesh['points']))
                check = mesh_collision(frame,closed_leaf_mesh)
                frame_records[-1].update(closed_leaf_gap_m=leaf_gap, leaf_intersection_check=check)
                frame_records[-1]['passed'] &= check['status'] == 'clear' and 0 <= leaf_gap <= .010001
        fixed_parents = sorted({o['parent'] for o in objects
            if o['name'].startswith(('door_hinge_pin__','door_hinge_plate__','door_hinge_continuous_bridge__'))})
        records.append(dict(door=door, objects=objects, adjacent_wall_meshes=near,
            closed_leaf_readback=closed_readback, pin_segments=pin_segments,
            actual_frame_installation=frame_records, fixed_hardware_parents=fixed_parents,
            fixed_owner_is_solid_frame=bool(frame_records) and all(name in {r['name'] for r in frame_records} for name in fixed_parents)))
    after = hashlib.sha256(blend.read_bytes()).hexdigest()
    result = dict(schema='rhg.door_installation_readback.v1', source_blend=str(blend),
        source_blend_sha256=before, source_unchanged=before == after,
        passed=bool(records) and before == after and all(len(row['actual_frame_installation']) == 3 and
            all(frame['passed'] for frame in row['actual_frame_installation']) and row['fixed_owner_is_solid_frame'] for row in records),
        physical_qualified=False, doors=records)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2))
    print(json.dumps(dict(passed=result['passed'],source_unchanged=result['source_unchanged'], doors=len(records),
                         output=str(args.output))))
    if not result['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
