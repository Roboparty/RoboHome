"""Apply uploaded wall/door finishes to a narrow fixture for the saved verifier."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def main():
    import bpy
    code = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(code))
    from structural_material_selection import select_structural_materials
    from structural_material_application import apply_structural_materials
    import blender_replace_render as adapter

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--wall-material-id', required=True)
    parser.add_argument('--door-family-id', required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    if args.out.exists():
        raise ValueError('Fixture output must be new')
    args.out.mkdir(parents=True)
    scene_id = 'uploaded_structural_fixture'
    selected = select_structural_materials(args.catalog, scene_id, 20261009, {},
        wall_material_id=args.wall_material_id, door_family_id=args.door_family_id)
    helpers = code.parent
    sys.path.insert(0, str(helpers))
    renderer = adapter.load_module('uploaded_fixture_renderer',
        code.parents[3]/'scripts/internal/render/rhg_render_cinematic_v0_2_v10_49_asset_library_hdr_pbr.py')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    original = bpy.data.materials.new('fixture_original')
    original.use_nodes = True
    shell = []
    for index, name in enumerate(('shell_internal_wall_fixture', 'interior_door_leaf_fixture',
                                 'interior_door_frame_fixture', 'entity__fixture_furniture')):
        bpy.ops.mesh.primitive_cube_add(size=1, location=(index*1.5, 0, .5))
        obj = bpy.context.object
        obj.name = name
        obj.data.materials.append(original)
        if name.startswith('entity__'):
            obj['entity_id'] = 'fixture_furniture'
        else:
            shell.append(name)
    before = adapter.material_record(original)['signature_sha256']
    applied = apply_structural_materials(bpy, selected, shell, renderer, adapter.material_record)
    if adapter.material_record(original)['signature_sha256'] != before:
        raise ValueError('Fixture furniture material changed')
    bpy.ops.file.pack_all()
    resources = [{'image_name':image.name, 'packed':bool(image.packed_file),
                  'size':list(image.size), 'packed_sha256':hashlib.sha256(bytes(image.packed_file.data)).hexdigest()}
                 for image in bpy.data.images if image.source == 'FILE' and image.packed_file]
    if len(resources) != 6:
        raise ValueError('Fixture expected three uploaded channels per wall/door set')
    material_path = args.out/'structural_material_manifest.json'
    adapter.write_json(material_path, applied)
    manifest = {'scene_id':scene_id, 'entities':[{'entity_id':'fixture_furniture'}],
                'structural_material_manifest':{'path':material_path.name, 'sha256':adapter.sha256(material_path)}}
    audit = {'shell_geometry_sha256':{name:adapter.geometry_signature(bpy.data.objects[name]) for name in shell},
             'packed_image_resources':resources, 'material_signatures':{original.name:before},
             'fixture_scope':'three_structural_surfaces_and_one_untouched_furniture_surface_not_a_generated_house',
             'rendered':False, 'usd_physics_isaac':'not_run'}
    adapter.write_json(args.out/'composition_manifest.runtime.json', manifest)
    adapter.write_json(args.out/'real_asset_import_audit.json', audit)
    # Unlike the mainline's loaded baseline, an untitled first save remaps image paths.
    bpy.ops.wm.save_as_mainfile(filepath=str(args.out/(scene_id+'.blend')), relative_remap=False)
    print(json.dumps({'fixture_saved':True, 'scene':str(args.out),
                      'selected_wall':args.wall_material_id, 'selected_door':args.door_family_id,
                      'surface_counts':applied['application']['role_surface_counts'],
                      'packed_resource_count':len(resources), 'rendered':False}), flush=True)


if __name__ == '__main__':
    main()
