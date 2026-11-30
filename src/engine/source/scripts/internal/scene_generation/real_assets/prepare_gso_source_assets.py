"""Create isolated textured GSO derivatives from checksum-verified source ZIPs.

Run with Blender --background --python this_file -- --library-root ROOT
--output-root OUT. Archives must already exist in OUT/archives.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import stat
import struct
import sys
import zipfile


ASSETS = {
    'Footed_Bowl_Sand': 'bowl',
    'Threshold_Dinner_Plate_Square_Rim_White_Porcelain': 'plate',
    'ACE_Coffee_Mug_Kristen_16_oz_cup': 'cup',
}
CANONICAL_TRANSFORM = [1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1]


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def extract_source_archive(archive, destination):
    destination = Path(destination).resolve()
    with zipfile.ZipFile(archive) as stream:
        members = stream.infolist()
        targets = set()
        for member in members:
            relative = PurePosixPath(member.filename)
            target = destination.joinpath(*relative.parts)
            mode = member.external_attr >> 16
            if (relative.is_absolute() or '..' in relative.parts or '\\' in member.filename
                    or ':' in member.filename or stat.S_ISLNK(mode)
                    or not target.resolve().is_relative_to(destination)
                    or target in targets):
                raise ValueError('Unsafe archive member: ' + member.filename)
            targets.add(target)
        destination.mkdir(parents=True, exist_ok=True)
        files = []
        for member in members:
            target = destination / member.filename
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with stream.open(member) as source, target.open('wb') as output:
                    shutil.copyfileobj(source, output)
                files.append(target)
    return files


def validate_derivative(metadata):
    for filename, expected in metadata['source_files_sha256'].items():
        path = Path(filename)
        if not path.is_file() or sha256(path) != expected:
            raise ValueError('Source changed or hash mismatch: ' + filename)
    derivative = Path(metadata['derivative_path'])
    if not derivative.is_file() or sha256(derivative) != metadata['derivative_sha256']:
        raise ValueError('Derivative changed or hash mismatch: ' + str(derivative))


def read_record(library_root, asset_id):
    index = Path(library_root) / 'registry/asset_index.sqlite3'
    connection = sqlite3.connect(index.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        row = connection.execute('SELECT record_json FROM assets WHERE asset_id=?', (asset_id,)).fetchone()
    finally:
        connection.close()
    if not row:
        raise ValueError('Registered GSO asset absent: ' + asset_id)
    return json.loads(row[0])


def mesh_dimensions(meshes):
    points = [obj.matrix_world @ vertex.co for obj in meshes for vertex in obj.data.vertices]
    low = [min(p[i] for p in points) for i in range(3)]
    high = [max(p[i] for p in points) for i in range(3)]
    return [high[i] - low[i] for i in range(3)], low, high


def embedded_image_hashes(path):
    content = Path(path).read_bytes()
    if content[:4] != b'glTF':
        raise ValueError('Derivative is not a binary glTF')
    offset, document, binary = 12, None, None
    while offset < len(content):
        length, kind = struct.unpack_from('<I4s', content, offset)
        chunk = content[offset + 8:offset + 8 + length]
        if kind == b'JSON':
            document = json.loads(chunk)
        elif kind == b'BIN\x00':
            binary = chunk
        offset += 8 + length
    if not document or binary is None:
        raise ValueError('Missing GLB JSON or binary chunk')
    hashes = []
    for image in document.get('images', []):
        if 'bufferView' not in image:
            raise ValueError('Derivative image is not embedded')
        view = document['bufferViews'][image['bufferView']]
        start = view.get('byteOffset', 0)
        hashes.append(hashlib.sha256(binary[start:start + view['byteLength']]).hexdigest())
    return hashes


def source_material_audit(meshes):
    images, materials = [], []
    for obj in meshes:
        if not obj.data.uv_layers:
            raise ValueError('Missing source UV map: ' + obj.name)
        for slot in obj.material_slots:
            material = slot.material
            if not material or not material.node_tree:
                raise ValueError('Missing source material')
            tree = material.node_tree
            textured = False
            for node in tree.nodes:
                if node.type != 'TEX_IMAGE':
                    continue
                image = node.image
                if image and not image.has_data:
                    _ = image.pixels[0] if len(image.pixels) else None
                if not image or not image.has_data or min(image.size) <= 0:
                    raise ValueError('Source image is missing or unloaded')
                if not any(link.from_node == node and link.to_socket.name == 'Base Color' for link in tree.links):
                    continue
                images.append({'name': image.name, 'size': list(image.size), 'path': image.filepath})
                textured = True
            if not textured:
                raise ValueError('Source texture is not connected to base color')
            materials.append(material.name)
    if not materials:
        raise ValueError('Source asset has no materials')
    return {'materials': materials, 'base_color_images': images}


def render_preview(bpy, meshes, output):
    from mathutils import Vector
    dimensions, low, high = mesh_dimensions(meshes)
    center = Vector([(a + b) / 2 for a, b in zip(low, high)])
    span = max(dimensions)
    camera_data = bpy.data.cameras.new('GSO_source_preview')
    camera = bpy.data.objects.new('GSO_source_preview', camera_data)
    bpy.context.scene.collection.objects.link(camera)
    camera.location = center + Vector((span * 1.2, -span * 1.8, span * 1.35))
    camera.rotation_euler = (center - camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera_data.type = 'ORTHO'
    camera_data.ortho_scale = span * 1.6
    scene = bpy.context.scene
    scene.camera = camera
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 24
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = 8
    scene.render.resolution_x = 640
    scene.render.resolution_y = 640
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.view_settings.view_transform = 'Standard'
    scene.world.use_nodes = True
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value = (.65, .65, .65, 1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = .7
    light_data = bpy.data.lights.new('GSO_source_preview_key', 'AREA')
    light_data.energy = span * span * 30
    light_data.shape = 'DISK'
    light_data.size = span * 3
    light = bpy.data.objects.new('GSO_source_preview_key', light_data)
    scene.collection.objects.link(light)
    light.location = center + Vector((-span * 1.5, -span, span * 3))
    light.rotation_euler = (center - light.location).to_track_quat('-Z', 'Y').to_euler()
    scene.render.filepath = str(output)
    bpy.ops.render.render(write_still=True)


def prepare_asset(bpy, library_root, output_root, name, category, no_preview=False):
    record = read_record(library_root, 'gso:' + name)
    source_file = next(f for f in record['files'] if f['relative_path'].endswith('.zip'))
    archive = output_root / 'archives' / (name + '.zip')
    if not archive.is_file():
        raise FileNotFoundError('Download registered archive first: ' + source_file['source_url'])
    archive_md5 = hashlib.md5(archive.read_bytes()).hexdigest()
    if archive_md5 != source_file['md5'] or archive.stat().st_size != source_file['size_bytes']:
        raise ValueError('Archive differs from registered source: ' + name)
    asset_dir = output_root / name
    provenance_path = asset_dir / 'provenance.json'
    if provenance_path.exists():
        validate_derivative(json.loads(provenance_path.read_text()))
    files = extract_source_archive(archive, asset_dir / 'original')
    original = asset_dir / 'original'
    obj_path = original / 'meshes/model.obj'
    texture = original / 'materials/textures/texture.png'
    mtl = original / 'meshes/model.mtl'
    # Gazebo resolves the MTL basename through its resource directory. Give
    # Blender the same original bytes beside the MTL, without editing it.
    resolved_texture = mtl.parent / 'texture.png'
    shutil.copyfile(texture, resolved_texture)
    if sha256(resolved_texture) != sha256(texture):
        raise ValueError('Texture path resolution changed source bytes')
    bpy.ops.wm.read_factory_settings(use_empty=False)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.ops.wm.obj_import(filepath=str(obj_path), forward_axis='Y', up_axis='Z')
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH']
    dimensions, _, _ = mesh_dimensions(meshes)
    raw_vertices = [[float(v) for v in line.split()[1:4]] for line in obj_path.read_text().splitlines() if line.startswith('v ')]
    raw_dimensions = [max(v[i] for v in raw_vertices) - min(v[i] for v in raw_vertices) for i in range(3)]
    if any(abs(a - b) > 1e-6 for a, b in zip(dimensions, raw_dimensions)):
        raise ValueError('OBJ import changed source axis or scale')
    source_audit = source_material_audit(meshes)
    for image in bpy.data.images:
        if image.source == 'FILE' and image.has_data:
            image.pack()
    derivative = asset_dir / (name + '.glb')
    bpy.ops.export_scene.gltf(filepath=str(derivative), export_format='GLB', use_selection=True,
                              export_yup=True, export_materials='EXPORT', export_image_format='AUTO')
    image_hashes = embedded_image_hashes(derivative)
    if image_hashes != [sha256(texture)]:
        raise ValueError('GLB embedded texture bytes differ from source texture')
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.ops.import_scene.gltf(filepath=str(derivative))
    imported = [obj for obj in bpy.context.scene.objects if obj.type == 'MESH']
    roundtrip_dimensions, _, _ = mesh_dimensions(imported)
    if any(abs(a - b) > 1e-6 for a, b in zip(dimensions, roundtrip_dimensions)):
        raise ValueError('GLB roundtrip changed source dimensions')
    roundtrip_audit = source_material_audit(imported)
    preview = asset_dir / 'source_preview.png'
    if not no_preview:
        render_preview(bpy, imported, preview)
    provenance = {
        'schema': 'gso.source_faithful_derivative.v1', 'asset_id': record['asset_id'],
        'source_license': record.get('source_license'), 'registered_source_file': source_file,
        'source_archive_path': str(archive), 'source_archive_sha256': sha256(archive),
        'source_archive_md5': archive_md5, 'registered_archive_match': True,
        'source_files_sha256': {str(path): sha256(path) for path in [archive, *files]},
        'source_obj_up_axis': 'Z', 'source_obj_dimensions_m': raw_dimensions,
        'obj_import_axes': {'forward_axis': 'Y', 'up_axis': 'Z'},
        'texture_resolution_copy': {'original': str(texture), 'resolved': str(resolved_texture), 'sha256': sha256(texture)},
        'source_material_audit': source_audit, 'glb_roundtrip_material_audit': roundtrip_audit,
        'glb_embedded_image_sha256': image_hashes, 'dimensions_m': dimensions,
        'derivative_path': str(derivative), 'derivative_sha256': sha256(derivative),
        'preview_path': None if no_preview else str(preview), 'preview_sha256': None if no_preview else sha256(preview),
        'preview_status': 'skipped' if no_preview else 'rendered',
        'blender_version': bpy.app.version_string, 'conversion_script_sha256': sha256(__file__),
        'original_material_parameters_preserved': True,
    }
    provenance_path.write_text(json.dumps(provenance, indent=2) + '\n')
    validate_derivative(provenance)
    candidate = {
        'asset_id': record['asset_id'], 'category': category, 'normalized_category': category,
        'display_name': record['display_name'], 'source': record['source'],
        'source_license': record.get('source_license'), 'canonical_path': str(derivative),
        'runtime_path': str(derivative), 'asset_sha256': sha256(derivative),
        'runtime_sha256': sha256(derivative), 'suffix': '.glb',
        'canonical_transform': CANONICAL_TRANSFORM, 'canonical_front_axis': '+Y',
        'dimensions_m': dimensions, 'asset_index_admission_status': record['admission_status'],
        'source_derivation_provenance': provenance,
    }
    (asset_dir / 'candidate.json').write_text(json.dumps(candidate, indent=2) + '\n')
    return candidate


def main():
    import bpy
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library-root', required=True, type=Path)
    parser.add_argument('--output-root', required=True, type=Path)
    parser.add_argument('--no-preview', action='store_true')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    args.output_root.mkdir(parents=True, exist_ok=True)
    candidates = [prepare_asset(bpy, args.library_root, args.output_root, name, category, args.no_preview)
                  for name, category in ASSETS.items()]
    output = args.output_root / 'gso_source_candidates.json'
    output.write_text(json.dumps(candidates, indent=2) + '\n')
    print(json.dumps({'passed': True, 'candidate_path': str(output), 'asset_count': len(candidates)}))


if __name__ == '__main__':
    main()
