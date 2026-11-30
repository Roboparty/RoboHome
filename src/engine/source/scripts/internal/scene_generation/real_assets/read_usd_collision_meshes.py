"""Read a USD's real static meshes through Blender; emit no substitute models."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import bpy


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--max-triangles', type=int, required=True)
    parser.add_argument('--selected-nodes', type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    source_sha = hashlib.sha256(args.input.read_bytes()).hexdigest()
    selected = set(json.loads(args.selected_nodes.read_text())) if args.selected_nodes else None
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.frame_set(1)
    bpy.ops.wm.usd_import(filepath=str(args.input), import_materials=False,
                          import_cameras=False, import_lights=False)
    bpy.context.view_layer.update()
    meshes, matched, triangles = [], set(), 0
    graph = bpy.context.evaluated_depsgraph_get()
    for instance in graph.object_instances:
        obj = instance.object
        names = {obj.name, str(obj.get('usd_prim_path') or '')}
        if selected is not None and not names & selected:
            continue
        if obj.type in {'CURVE', 'SURFACE', 'FONT', 'META', 'VOLUME', 'POINTCLOUD'}:
            raise ValueError('Unsupported USD source geometry: ' + obj.type)
        if obj.type != 'MESH':
            continue
        matched.update(names & selected if selected is not None else ())
        mesh = obj.to_mesh()
        try:
            mesh.calc_loop_triangles()
            triangles += len(mesh.loop_triangles)
            if triangles > args.max_triangles:
                raise ValueError('USD mesh triangle budget exceeded')
            matrix = instance.matrix_world
            vertices = [list(matrix @ vertex.co) for vertex in mesh.vertices]
            reflected = matrix.to_3x3().determinant() < 0
            faces = [list(reversed(face.vertices)) if reflected else list(face.vertices)
                     for face in mesh.loop_triangles]
            if faces:
                meshes.append(dict(name=obj.name, vertices=vertices, triangles=faces))
        finally:
            obj.to_mesh_clear()
    if selected is not None and matched != selected:
        raise ValueError('USD selected source node missing')
    if not meshes:
        raise ValueError('USD source contains no mesh geometry')
    if hashlib.sha256(args.input.read_bytes()).hexdigest() != source_sha:
        raise ValueError('USD source changed during mesh read')
    args.output.write_text(json.dumps(dict(schema='rhg.usd-source-mesh-read.v1',
        source_sha256=source_sha, frame=1, source_format='usd',
        geometry_repair_applied=False, triangle_count=triangles, meshes=meshes), allow_nan=False))


if __name__ == '__main__':
    main()
