"""Immutable Blender material libraries; conversion is an offline-only operation."""
import array
import hashlib
import json
import os
from pathlib import Path
import time

from official_mdl_adapter import digest


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def identity(item):
    source = item['canonical_path']
    runtime = item.get('runtime_path') or source
    return {'source_sha256': digest(source), 'runtime_sha256': digest(runtime),
            'canonical_transform': [float(v) for v in item.get('canonical_transform', [])]}


def image_content(image):
    # Blender loads image buffers lazily; reading size/pixels requests decoding.
    size = list(image.size)
    count = len(image.pixels)
    if not image.has_data or min(size) <= 0 or count == 0:
        raise ValueError('Unloaded prepared material image: ' + image.name)
    pixels = array.array('f', [0.]) * count
    image.pixels.foreach_get(pixels)
    return {'size': list(image.size), 'channels': image.channels,
            'color_space': image.colorspace_settings.name, 'alpha_mode': image.alpha_mode,
            'pixels_sha256': hashlib.sha256(pixels.tobytes()).hexdigest()}


def material_contract(material):
    from asset_import import material_record
    record = material_record(material)['node_graph']
    def normalize(graph, tree):
        for node in graph['nodes']:
            actual = tree.nodes[node['name']]
            if 'image' in node:
                node['image'] = image_content(actual.image)
            if 'node_group' in node:
                normalize(node['node_group'], actual.node_tree)
    normalize(record, material.node_tree)
    return fingerprint(record)


def mesh_key(mesh, item):
    return mesh.name.split('entity__' + item['entity_id'] + '__', 1)[-1]


def mesh_contract(mesh):
    # The compositor bakes placement into vertex coordinates. Source bytes and
    # canonical frame bind geometry; topology/UVs identify its material mapping.
    return fingerprint({'vertex_count': len(mesh.data.vertices),
        'polygons': [list(p.vertices) for p in mesh.data.polygons],
        'material_indices': [p.material_index for p in mesh.data.polygons],
        'uv': [[layer.name, [list(v.uv) for v in layer.data]] for layer in mesh.data.uv_layers]})


def export_library(item, meshes, bpy, report):
    if os.environ.get('RHG_MATERIAL_PHASE') != 'offline_prepare':
        raise RuntimeError('Material export is restricted to offline preparation')
    root = Path(os.environ['RHG_PREPARED_MATERIAL_ROOT'])
    source_identity = identity(item)
    out = root / fingerprint(source_identity) / str(time.time_ns())
    out.mkdir(parents=True, exist_ok=False)
    materials = {slot.material for mesh in meshes for slot in mesh.material_slots}
    if None in materials or not materials:
        raise ValueError('Missing source material slots')
    seen = set()
    def pack(tree):
        if tree.as_pointer() in seen:
            return
        seen.add(tree.as_pointer())
        for node in tree.nodes:
            image = getattr(node, 'image', None)
            if image:
                image_content(image)
                if not image.packed_file:
                    image.pack()
            nested = getattr(node, 'node_tree', None)
            if nested:
                pack(nested)
    for material in materials:
        pack(material.node_tree)
    rows = [{'mesh': mesh_key(mesh, item), 'geometry_uv_sha256': mesh_contract(mesh),
             'materials': [{'library_name': slot.material.name,
                            'contract_sha256': material_contract(slot.material)}
                           for slot in mesh.material_slots]} for mesh in meshes]
    if len({row['mesh'] for row in rows}) != len(rows):
        raise ValueError('Ambiguous source mesh names for prepared material binding')
    library = out / 'materials.blend'
    bpy.data.libraries.write(str(library), materials, fake_user=True, compress=True)
    manifest = {'schema': 'rhg.prepared_material_library.v1', 'identity': source_identity,
        'producer_sha256': digest(__file__), 'blender_version': bpy.app.version_string,
        'library_path': str(library), 'library_sha256': digest(library),
        'mesh_bindings': rows, 'source_material_compatibility': report,
        'appearance_status': 'pending_independent_asset_acceptance'}
    path = out / 'manifest.json'
    path.write_text(json.dumps(manifest, indent=2))
    ref = {'path': str(path), 'sha256': digest(path)}
    # Read back the serialized library and compare graphs and decoded image pixels.
    load_library(item, meshes, bpy, ref, require_acceptance=False)
    return ref


def load_library(item, meshes, bpy, ref, *, require_acceptance=True):
    if digest(ref['path']) != ref['sha256']:
        raise ValueError('Prepared material manifest changed')
    manifest = json.loads(Path(ref['path']).read_text())
    if manifest['schema'] != 'rhg.prepared_material_library.v1' or manifest['identity'] != identity(item):
        raise ValueError('Prepared material source/runtime/frame mismatch')
    if manifest['blender_version'] != bpy.app.version_string:
        raise ValueError('Prepared material Blender version mismatch')
    if digest(manifest['library_path']) != manifest['library_sha256']:
        raise ValueError('Prepared material library changed')
    if require_acceptance and manifest['source_material_compatibility'].get('translated_materials'):
        acceptance = ref.get('acceptance') or {}
        if not acceptance or digest(acceptance['path']) != acceptance['sha256']:
            raise ValueError('Prepared MDL material lacks independent asset acceptance')
        review = json.loads(Path(acceptance['path']).read_text())
        if review.get('manifest_sha256') != ref['sha256'] or review.get('passed') is not True:
            raise ValueError('Prepared MDL material acceptance failed or belongs to another library')
        for evidence in review['evidence']:
            if digest(evidence['path']) != evidence['sha256']:
                raise ValueError('Material acceptance evidence changed')
    rows = {row['mesh']: row for row in manifest['mesh_bindings']}
    current = {mesh_key(mesh, item): mesh for mesh in meshes}
    if rows.keys() != current.keys():
        raise ValueError('Prepared material mesh mapping differs')
    names = sorted({m['library_name'] for row in rows.values() for m in row['materials']})
    with bpy.data.libraries.load(manifest['library_path'], link=False) as (available, loaded):
        if not set(names) <= set(available.materials):
            raise ValueError('Prepared material absent from library')
        # Blender replaces elements of the assigned list with loaded datablocks.
        loaded.materials = list(names)
    material_map = dict(zip(names, loaded.materials))
    contracts = {name: material_contract(material) for name, material in material_map.items()}
    for name, mesh in current.items():
        row = rows[name]
        if mesh_contract(mesh) != row['geometry_uv_sha256'] or len(mesh.material_slots) != len(row['materials']):
            raise ValueError('Prepared material geometry/UV/slot mismatch: ' + name)
        for slot, entry in zip(mesh.material_slots, row['materials']):
            if contracts[entry['library_name']] != entry['contract_sha256']:
                raise ValueError('Prepared material graph or decoded pixels changed')
            slot.material = material_map[entry['library_name']]
    report = dict(manifest['source_material_compatibility'])
    report.update(prepared_material_artifact=ref, material_execution='load_verify_bind',
                  mdl_compile_requests=0, material_graph_readback_passed=True)
    return report


def resolve_reference(item):
    if item.get('prepared_material_artifact'):
        return item['prepared_material_artifact']
    index = os.environ.get('RHG_PREPARED_MATERIAL_INDEX')
    if index:
        return json.loads(Path(index).read_text())['artifacts'].get(fingerprint(identity(item)))
    return None
