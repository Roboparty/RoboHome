"""Save procedural regression meshes in Blender; not a real-asset house generator."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / 'source/packages/sim2real/geometry'))
from measured_pose import polygon_hull, polygon_centroid


def main():
    import bpy
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--request', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--initial', action='store_true')
    parser.add_argument('--always-collide', action='store_true')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    args.output.mkdir(parents=True, exist_ok=True)
    if args.initial:
        rows = []
        for identifier, xy, dims, z in (('body', [0.,0.], [1.2,.4,1.], 0.),
                ('cup', [0.,0.], [.2,.2,.2], 1.), ('fixed', [-2.,2.], [.4,.4,.5], 0.)):
            rows.append(dict(entity_id=identifier, room_id='room', role='fixture',
                asset_id='procedural-fixture-' + identifier, asset_sha256='a'*64,
                dimensions_m=dims, source_dimensions_m=dims, uniform_scale=1.,
                center_xy_m=xy, base_z_m=z, yaw_deg=0., canonical_front_axis='+Y'))
        rows[1]['supported_by_entity_id'] = 'body'
        manifest = dict(scene_id='geometry_fixture', entities=rows,
            floor_plan=dict(rooms=[dict(room_id='room', bounds_m=[-5,-5,5,5])]),
            fixed_layout_real_asset_binding=dict(final_binding_passed=True,
                binding_phase='final', uniform_scale_only=True,
                preserve_source_materials=True, source_scene='procedural_fixture'),
            joint_request=dict(sha256='1'*64, mode='locked', task_text='Geometry regression only',
                               relations=[], effective_policies={}))
    else:
        manifest = json.loads(args.manifest.read_text())
        request = json.loads(args.request.read_text())
        index = request.get('repair', {}).get('next_attempt_index', 1)
        for row in manifest['entities'][:2]:
            row['center_xy_m'] = [.7, 0.]
            row['yaw_deg'] = 0. if index == 1 or args.always_collide else 90.
        manifest['joint_request']['sha256'] = hashlib.sha256(args.request.read_bytes()).hexdigest()
    bpy.ops.wm.read_factory_settings(use_empty=True)

    def cube(name, center, dims, yaw=0., identifier=None):
        bpy.ops.mesh.primitive_cube_add(size=1., location=center)
        obj = bpy.context.object
        obj.name = name
        obj.scale = dims
        obj.rotation_euler.z = math.radians(yaw)
        if identifier is not None:
            obj['entity_id'] = identifier
        bpy.context.view_layer.update()
        return obj

    cube('floor', [0,0,-.1], [10,10,.2])
    cube('wall', [1.1,0,1.5], [.2,6,3])
    for row in manifest['entities']:
        dims = row['dimensions_m']
        obj = cube(row['entity_id'], [*row['center_xy_m'], row['base_z_m']+dims[2]/2],
                   dims, row['yaw_deg'], row['entity_id'])
        points = [tuple(obj.matrix_world @ vertex.co) for vertex in obj.data.vertices]
        row['world_bbox_m'] = [[min(p[i] for p in points) for i in range(3)],
                               [max(p[i] for p in points) for i in range(3)]]
        row['visual_footprint_polygon_xy_m'] = polygon_hull([(p[0],p[1]) for p in points])
        row['actual_center_xy_m'] = polygon_centroid(row['visual_footprint_polygon_xy_m'])
        angle = math.radians(row['yaw_deg']+90)
        row['world_front_vector_xy'] = [math.cos(angle), math.sin(angle)]
        if row['entity_id'] == 'body':
            row['selected_support_surface'] = dict(status='fixture_only_unmeasured', support='floor',
                pose=[*row['center_xy_m'],row['yaw_deg']])
    bpy.ops.wm.save_as_mainfile(filepath=str(args.output / 'geometry_fixture.blend'))
    (args.output / 'generated.json').write_text(json.dumps(manifest, indent=2)+'\n')


if __name__ == '__main__':
    main()
