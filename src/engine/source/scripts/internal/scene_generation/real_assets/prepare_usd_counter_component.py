"""Reference original cabinet USD while excluding its separate sink/faucet mesh."""
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[6]))
import rhg_paths

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys


SOURCE_ID = 'artvip:Scenes/kitchen/cupboard/model_cupboard'
EXCLUDED = ['/root/E_body_2/E_IsLand_06_4/P_6ac67fd696d257dc']
IDENTITY = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def aperture_metadata(evidence, wrapper_sha256):
    if evidence['source_sha256'] != wrapper_sha256:
        raise ValueError('Aperture evidence wrapper hash mismatch')
    loops = sorted(evidence['loops'], key=lambda loop: loop['area_m2'], reverse=True)
    if len(loops) != 2 or evidence['boundary_degree_counts'] != {'2': sum(len(loop['vertices_xyz_m']) for loop in loops)}:
        raise ValueError('Aperture evidence must contain two simple boundary loops')
    offset = [-value for value in evidence['source_hull_centroid_xy_m']]
    polygon = [[point[i] + offset[i] for i in range(2)] for point in loops[1]['vertices_xyz_m']]
    bounds = [[min(p[i] for p in polygon) for i in range(2)],
              [max(p[i] for p in polygon) for i in range(2)]]
    return {'source_aperture_center_xy_m': [(a+b)/2 for a,b in zip(*bounds)],
            'source_aperture_bounds_xy_m': bounds, 'source_aperture_polygon_xy_m': polygon,
            'source_aperture_coordinate_frame': 'unscaled_canonical_visual_hull_centroid_xy',
            'source_aperture_measurement_evidence': evidence}


def attach_aperture_evidence(output, evidence_path):
    provenance_path = output / 'provenance.json'
    candidate_path = output / 'counter_component_candidates.json'
    provenance = json.loads(provenance_path.read_text())
    validate_provenance(provenance)
    evidence = rhg_paths.resolve(json.loads(evidence_path.read_text()))
    # Measured with the production compositor hull/centroid functions on this
    # exact wrapper, including the small protrusion on the rear cabinet edge.
    if evidence['source_sha256'] != '54cb9e726301972d2cbb45b2cb887abccda7503cd42c765c2f5d959b833c8bcd':
        raise ValueError('No verified hull anchor for this wrapper')
    evidence['source_hull_centroid_xy_m'] = [2.323286646521325e-07, 2.377517372954274e-06]
    evidence['source_hull_polygon_xy_m'] = [[-1.1020999,-.40000001],[1.10210013,-.40000001],
        [1.10210013,.40000001],[.46333221,.4000071],[-.0571703,.40000671],
        [-.5511741,.4000057],[-1.1020999,.40000001]]
    evidence['hull_anchor_method'] = 'Blender world vertices; production compositor _polygon_hull and _polygon_centroid'
    fields = aperture_metadata(evidence, provenance['wrapper_sha256'])
    fields['source_aperture_measurement_evidence_sha256'] = sha256(evidence_path)
    fields['source_aperture_measurement_evidence_path'] = str(evidence_path)
    provenance.update(fields)
    candidates = json.loads(candidate_path.read_text())
    for candidate in candidates:
        if candidate['asset_sha256'] != provenance['wrapper_sha256']:
            raise ValueError('Candidate wrapper hash mismatch')
        candidate['source_component_provenance'] = provenance
    provenance_path.write_text(json.dumps(provenance, indent=2)+'\n')
    candidate_path.write_text(json.dumps(candidates, indent=2)+'\n')
    print(json.dumps(fields))


def validate_component_selection(mesh_paths, excluded):
    if not excluded or set(excluded) - set(mesh_paths):
        raise ValueError('Excluded path is not source mesh geometry')
    kept = sorted(set(mesh_paths) - set(excluded))
    if not kept:
        raise ValueError('Component selection would be empty')
    return kept


def validate_provenance(provenance):
    if not provenance.get('source_files_sha256'):
        raise ValueError('Missing source dependency provenance')
    for name, expected in provenance['source_files_sha256'].items():
        if not Path(name).is_file() or sha256(name) != expected:
            raise ValueError('Changed source dependency: ' + name)
    path = Path(provenance['wrapper_path'])
    if not path.is_file() or sha256(path) != provenance['wrapper_sha256']:
        raise ValueError('Changed component wrapper')


def prim_signature(prim):
    from pxr import Usd, UsdGeom
    records = []
    for child in Usd.PrimRange(prim):
        attributes = []
        for attribute in child.GetAttributes():
            values = {'default': repr(attribute.Get())}
            values.update({str(time): repr(attribute.Get(time)) for time in attribute.GetTimeSamples()})
            attributes.append((attribute.GetName(), str(attribute.GetTypeName()), values))
        relationships = [(rel.GetName(), [str(p) for p in rel.GetTargets()]) for rel in child.GetRelationships()]
        records.append({'path': str(child.GetPath()), 'attributes': sorted(attributes),
                        'relationships': sorted(relationships)})
    transform = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
    record = {'prims': records, 'world_transform': [list(row) for row in transform]}
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


def module_from_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepare(args):
    import bpy
    from pxr import Usd, UsdGeom, UsdShade
    source = args.source.resolve()
    output = args.output_root.resolve()
    output.mkdir(parents=True, exist_ok=True)
    provenance_path = output / 'provenance.json'
    if provenance_path.exists():
        validate_provenance(json.loads(provenance_path.read_text()))
    stage = Usd.Stage.Open(str(source))
    root = stage.GetDefaultPrim()
    if not root or str(root.GetPath()) != '/root':
        raise ValueError('Unexpected source default prim')
    source_hashes = {layer.realPath: sha256(layer.realPath) for layer in stage.GetUsedLayers() if layer.realPath}
    mesh_paths = [str(prim.GetPath()) for prim in stage.Traverse() if prim.IsA(UsdGeom.Mesh)]
    kept = validate_component_selection(mesh_paths, EXCLUDED)
    source_signatures = {path: prim_signature(stage.GetPrimAtPath(path)) for path in kept}
    source_bindings = {}
    for path in kept:
        material, _ = UsdShade.MaterialBindingAPI(stage.GetPrimAtPath(path)).ComputeBoundMaterial()
        source_bindings[path] = str(material.GetPath()) if material else None
    wrapper = output / 'cabinet_without_sink.usda'
    if wrapper.exists():
        component = Usd.Stage.Open(str(wrapper))
    else:
        component = Usd.Stage.CreateNew(str(wrapper))
        reference_root = component.DefinePrim(root.GetPath(), root.GetTypeName())
        reference_root.GetReferences().AddReference(str(source), root.GetPath())
        component.SetDefaultPrim(reference_root)
        UsdGeom.SetStageUpAxis(component, UsdGeom.GetStageUpAxis(stage))
        UsdGeom.SetStageMetersPerUnit(component, UsdGeom.GetStageMetersPerUnit(stage))
        for path in EXCLUDED:
            component.OverridePrim(path).SetActive(False)
        component.GetRootLayer().Save()
    actual_paths = sorted(str(prim.GetPath()) for prim in component.Traverse() if prim.IsA(UsdGeom.Mesh))
    if actual_paths != kept:
        raise ValueError('Wrapper retained unexpected mesh prims')
    component_bindings = {}
    for path in kept:
        prim = component.GetPrimAtPath(path)
        if prim_signature(prim) != source_signatures[path]:
            raise ValueError('Retained source mesh data or transform changed: ' + path)
        material, _ = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
        component_bindings[path] = str(material.GetPath()) if material else None
    if source_bindings != component_bindings:
        raise ValueError('Source material bindings changed')
    sys.path.insert(0, str(args.code_dir))
    import asset_import as adapter
    import usd_material_compat
    preview_module = None if args.no_preview else module_from_file('component_source_preview', args.preview_module)
    bpy.ops.wm.read_factory_settings(use_empty=False)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.ops.wm.usd_import(filepath=str(wrapper))
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH']
    if len(meshes) != len(kept) or any(obj.name == Path(EXCLUDED[0]).name for obj in meshes):
        raise ValueError('Blender imported unexpected component mesh count or excluded sink')
    item = {'entity_id': 'counter_component', 'canonical_path': str(wrapper), 'runtime_path': str(wrapper)}
    compatibility = usd_material_compat.apply_source_material_compatibility(item, meshes, bpy)
    if compatibility['translated_materials']:
        raise ValueError('Cabinet requires material conversion; component must retain native source graphs')
    source_hashes.update(usd_material_compat.source_dependencies(item, meshes, compatibility, bpy))
    materials = [{'object': obj.name, 'materials': [adapter.material_record(slot.material) for slot in obj.material_slots]} for obj in meshes]
    if any(not record['materials'] for record in materials):
        raise ValueError('Component mesh lacks source material')
    low, high = adapter.mesh_bounds(meshes)
    dimensions = [b-a for a,b in zip(low,high)]
    planes = adapter.upward_planes(meshes)
    significant = [plane for plane in planes if plane['area_m2'] > dimensions[0]*dimensions[1]*.5]
    if not significant:
        raise ValueError('No broad source worktop plane')
    worktop = max(significant, key=lambda plane: plane['height_m'])
    worktop_height = worktop['height_m'] - low[2]
    if abs(worktop['height_m'] - high[2]) > .003:
        raise ValueError('An accessory remains above the source worktop')
    previews = {}
    preview = output / 'component_preview.png'
    if not args.no_preview:
        preview_module.render_preview(bpy, meshes, preview)
        from mathutils import Vector
        center = Vector([(a+b)/2 for a,b in zip(low, high)])
        span = max(dimensions)
        previews = {'rear': {'path': str(preview), 'sha256': sha256(preview)}}
        for view, offset in [('front', (1.2, 1.8, 1.35)), ('top', (0, 0, 2))]:
            camera = bpy.context.scene.camera
            camera.location = center + Vector(offset) * span
            camera.rotation_euler = (center - camera.location).to_track_quat('-Z', 'Y').to_euler()
            path = output / ('component_' + view + '.png')
            bpy.context.scene.render.filepath = str(path)
            bpy.ops.render.render(write_still=True)
            previews[view] = {'path': str(path), 'sha256': sha256(path)}
    for path, expected in source_hashes.items():
        if sha256(path) != expected:
            raise ValueError('Original source changed during component preparation')
    provenance = {
        'schema': 'usd.source_component.v1', 'source_asset_id': SOURCE_ID,
        'source_root_path': str(source), 'source_root_sha256': sha256(source),
        'source_files_sha256': source_hashes, 'wrapper_path': str(wrapper), 'wrapper_sha256': sha256(wrapper),
        'kept_prim_paths': kept, 'excluded_prim_paths': EXCLUDED,
        'excluded_component': 'original integrated sink basin and faucet',
        'original_geometry_preserved': True, 'original_material_bindings_preserved': True,
        'retained_prim_signatures': source_signatures, 'retained_material_bindings': source_bindings,
        'stage_metadata': {'up_axis': str(UsdGeom.GetStageUpAxis(stage)), 'meters_per_unit': UsdGeom.GetStageMetersPerUnit(stage), 'default_prim': str(root.GetPath())},
        'dimensions_m': dimensions, 'functional_worktop_height_m': worktop_height,
        'functional_worktop_plane': worktop, 'mesh_material_records': materials,
        'preview_path': None if args.no_preview else str(preview), 'preview_sha256': None if args.no_preview else sha256(preview),
        'preview_status': 'skipped' if args.no_preview else 'rendered',
        'previews': previews, 'original_worktop_aperture_preserved': True,
        'preparation_script_sha256': sha256(__file__), 'blender_version': bpy.app.version_string,
    }
    provenance_path.write_text(json.dumps(provenance, indent=2) + '\n')
    validate_provenance(provenance)
    candidate = {
        'asset_id': SOURCE_ID + ':cabinet_worktop_component', 'source_asset_id': SOURCE_ID,
        'source': 'ArtVIP', 'display_name': 'Kitchen cabinet and worktop component',
        'category': 'kitchen counter', 'normalized_category': 'kitchen counter',
        'canonical_path': str(wrapper), 'runtime_path': str(wrapper),
        'asset_sha256': sha256(wrapper), 'runtime_sha256': sha256(wrapper),
        'suffix': '.usda', 'canonical_transform': IDENTITY, 'canonical_front_axis': '+Y',
        'dimensions_m': dimensions, 'source_support_plane_offset_m': worktop_height,
        'functional_worktop_height_m': worktop_height, 'source_component_provenance': provenance,
        'asset_index_admission_status': 'ISOLATED_VERIFIED_SOURCE_COMPONENT',
    }
    (output / 'counter_component_candidates.json').write_text(json.dumps([candidate], indent=2) + '\n')
    print(json.dumps({'passed': True, 'candidate_path': str(output / 'counter_component_candidates.json'),
                      'retained_mesh_count': len(kept), 'excluded_mesh_count': len(EXCLUDED),
                      'dimensions_m': dimensions, 'functional_worktop_height_m': worktop_height}))


def main():
    values = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else sys.argv[1:]
    if '--attach-aperture-evidence' in values:
        parser = argparse.ArgumentParser()
        parser.add_argument('--attach-aperture-evidence', required=True, type=Path)
        parser.add_argument('--output-root', required=True, type=Path)
        args = parser.parse_args(values)
        attach_aperture_evidence(args.output_root, args.attach_aperture_evidence)
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-preview', action='store_true')
    for name in ('source', 'output-root', 'code-dir', 'preview-module'):
        parser.add_argument('--' + name, required=True, type=Path)
    prepare(parser.parse_args(sys.argv[sys.argv.index('--') + 1:]))


if __name__ == '__main__':
    main()
