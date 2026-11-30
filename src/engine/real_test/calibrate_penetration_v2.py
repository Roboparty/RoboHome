"""Create, save and reopen known box contacts through Blender's actual storage."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def main():
    import bpy
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    args.output.mkdir(parents=True, exist_ok=False)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    offsets = [0., .01, .05, .1, .2, .5, 1., 2., 5.]
    pairs = []
    for scale in (0., 10., 100.):
        for mm in offsets:
            for sign in (-1., 1.):
                names = []
                for side in (0, 1):
                    bpy.ops.mesh.primitive_cube_add(size=1., location=(
                        scale + side * (1. - sign * mm / 1000.), 0., 0.))
                    obj = bpy.context.object
                    obj.name = 'pair_%03d_%d' % (len(pairs), side)
                    names.append(obj.name)
                pairs.append(dict(objects=names, intended_signed_overlap_m=sign*mm/1000.,
                                  world_offset_m=scale))
    blend = args.output / 'known_offsets.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(blend))
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    for row in pairs:
        meshes = []
        for name in row.pop('objects'):
            obj = bpy.data.objects[name]
            obj.data.calc_loop_triangles()
            vertices = [list(obj.matrix_world @ v.co) for v in obj.data.vertices]
            meshes.append(dict(name=name, vertices=vertices,
                               triangles=[list(t.vertices) for t in obj.data.loop_triangles]))
        row['meshes'] = meshes
        row['measured_signed_overlap_m'] = (
            max(v[0] for v in meshes[0]['vertices']) - min(v[0] for v in meshes[1]['vertices']))
    result = dict(schema='rhg.blender-contact-calibration.v1',
        blender_version=bpy.app.version_string, scene_sha256=hashlib.sha256(blend.read_bytes()).hexdigest(),
        pairs=pairs, scope='saved_reopened_axis_aligned_boxes_at_three_world_offsets',
        universal_penetration_allowance_m=0., physics_executed=False)
    (args.output / 'measurements.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(dict(pairs=len(pairs), output=str(args.output))), flush=True)


if __name__ == '__main__':
    main()
