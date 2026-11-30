"""Bounded structural mappings for registered uploaded ambientCG image sets."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile

from stage_checkpoint import atomic_json

COLLECTION = 'materials/interior_blender_20261009'
RESOURCES = '\u8d44\u6e90\u4f9d\u8d56'
DOOR_WOOD = {'Wood049', 'Wood051'}
WALL_PREFIXES = ('Wallpaper', 'PaintedPlaster', 'Plaster', 'Paint')
CONVERSION = 'normal_dx_to_gl_encoded_green_255_minus_g_v1'


def _digest(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(1024*1024), b''):
            digest.update(block)
    return digest.hexdigest()


def convert_directx_normal(source, cache, digest=_digest):
    from PIL import Image
    source = Path(source)
    source_hash = digest(source)
    directory = Path(cache)/source_hash
    directory.mkdir(parents=True, exist_ok=True)
    target, receipt = directory/'normal_gl.png', directory/'conversion.json'
    with (directory/'conversion.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if target.is_file() and receipt.is_file():
            try:
                saved = json.loads(receipt.read_text())
                if (saved['transform'] == CONVERSION and saved['source_sha256'] == source_hash
                        and saved['sha256'] == digest(target)):
                    return {**saved, 'source_path':str(target), 'original_path':str(source),
                            'receipt_path':str(receipt), 'cache_hit':True}
            except (OSError, ValueError, KeyError, TypeError):
                pass
        with Image.open(source) as image:
            image.load()
            if image.mode not in ('RGB', 'RGBA'):
                raise ValueError('normal_conversion_requires_encoded_8bit_RGB_or_RGBA')
            channels = list(image.split())
            channels[1] = channels[1].point(lambda value: 255-value)
            converted = Image.merge(image.mode, channels)
            if digest(source) != source_hash:
                raise ValueError('normal_source_changed_during_conversion')
            with tempfile.NamedTemporaryFile(suffix='.png', dir=directory, delete=False) as handle:
                temporary = Path(handle.name)
            try:
                converted.save(temporary, format='PNG')
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
            saved = {'schema':'rhg.normal_conversion.v1', 'transform':CONVERSION,
                     'source_sha256':source_hash, 'sha256':digest(target),
                     'image_size':list(image.size), 'image_mode':image.mode,
                     'source_convention':'DirectX', 'target_convention':'OpenGL',
                     'original_path':str(source), 'source_path':str(target)}
        atomic_json(receipt, saved)
        return {**saved, 'receipt_path':str(receipt), 'cache_hit':False}


def _contained(root, relative):
    path = root/relative
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('uploaded_material_path_escapes_collection')
    return path


def uploaded_descriptors(library, cache, watch, hashes, expanded=True):
    library = Path(library)
    registry = library/'registry/manifest.json'
    manifest = json.loads(registry.read_text())
    link = next((row for row in manifest.get('links', []) if row.get('library_path') == COLLECTION), None)
    if link is None:
        return [], []
    root = library/COLLECTION
    index_relative = Path(link.get('material_catalog', 'registry/interior_materials_20261009.jsonl'))
    if index_relative.is_absolute() or '..' in index_relative.parts:
        raise ValueError('uploaded_material_catalog_path_must_be_library_relative')
    index = library/index_relative
    if (not index.resolve().is_relative_to(library.resolve())
            and index.resolve() != (root/'material_assets.jsonl').resolve()):
        raise ValueError('uploaded_material_catalog_target_outside_registered_collection')
    watch.update((str(root), str(index)))
    expected = link.get('metadata_sha256', {}).get('material_assets.jsonl')
    if expected and hashes.digest(index) != expected:
        raise ValueError('uploaded_material_catalog_hash_mismatch')
    with index.open() as stream:
        rows = [json.loads(line) for line in stream if line.strip()]

    # Index only directory names; no Blender preset loading or whole image scan.
    folders = {}
    for size in ('large', 'small'):
        parent = root/RESOURCES/size
        watch.add(str(parent))
        if not parent.is_dir():
            continue
        for category in sorted(parent.iterdir()):
            if not category.is_dir():
                continue
            watch.add(str(category))
            for folder in sorted(category.iterdir()):
                if folder.is_dir():
                    folders.setdefault(folder.name.split('_', 1)[0], []).append(folder)
    descriptors, rejected = [], []
    if expanded:
        from interior_material_evidence import load_evidence, admitted_role, EVIDENCE
        evidence = load_evidence()
        watch.add(str(EVIDENCE))
    floor_counts = {'floor_dry':0,'floor_wet':0}
    floor_attempts = {'floor_dry':0,'floor_wet':0}
    exhausted = set()
    floor_contents = {'floor_dry':{},'floor_wet':{}}
    for row in rows:
        name = row.get('blender_material_name', '')
        if not expanded and not row.get('source_kind', '').startswith('ambientCG'):
            continue
        category = row.get('category')
        wall = category == 'wall' and name.startswith(WALL_PREFIXES)
        wood = category == 'wood' and name in DOOR_WOOD
        cloth = category == 'fabric' and name == 'Fabric032'
        floor_role = 'floor_dry' if category == 'floor' and name.startswith('WoodFloor') else 'floor_wet' if category in ('tile','terrazzo') and name.startswith(('Tiles','Terrazzo')) else None
        if expanded:
            role, use_basis = admitted_role(row, evidence)
            if role is None:
                rejected.append({'material_id':row.get('asset_id'), 'category':category,
                                 'reason':use_basis, 'status':'not_admitted'})
                continue
            wall, wood = role == 'interior_wall', role == 'door_family'
            floor_role = role if role in floor_counts else None
        if not expanded and floor_role and floor_counts[floor_role] >= 8:
            continue
        if not expanded and floor_role and floor_attempts[floor_role] >= 32:
            if floor_role not in exhausted:
                rejected.append({'material_id':None,'role':floor_role,
                                 'reason':'registered_floor_preparation_budget_exhausted',
                                 'attempted_source_sets':32,'qualified_distinct_source_sets':floor_counts[floor_role]})
                exhausted.add(floor_role)
            continue
        if not (wall or wood or cloth or floor_role):
            continue
        role = floor_role or ('door_family' if wood else 'interior_wall')
        if floor_role:floor_attempts[floor_role] += 1
        try:
            candidates = folders.get(name, [])
            if len(candidates) != 1:
                raise ValueError('uploaded_material_set_missing_or_ambiguous')
            folder = candidates[0]
            watch.add(str(folder))
            paths, original_maps = {}, {}
            for label, channel in (('Color','baseColor'), ('Roughness','roughness'),
                                   ('NormalDX','normal'), ('Displacement','displacement')):
                files = sorted(p for p in folder.iterdir()
                               if p.name.startswith(name+'_') and '_'+label+'.' in p.name
                               and p.suffix.lower() in ('.jpg', '.jpeg', '.png'))
                if len(files) != 1:
                    raise ValueError('uploaded_material_required_map_missing_or_ambiguous:'+label)
                path = files[0]
                _contained(root, path.relative_to(root))
                watch.add(str(path))
                original_maps[channel] = {'source_path':str(path), 'sha256':hashes.digest(path)}
                if channel != 'displacement':
                    paths[channel] = str(path)
            converted = convert_directx_normal(paths['normal'], Path(cache)/'normal_dx_to_gl', hashes.digest)
            paths['normal'] = converted['source_path']
            watch.update((converted['source_path'], converted['receipt_path']))
            normal_conversion = {'source_path':converted['original_path'],
                                 'source_sha256':converted['source_sha256'],
                                 'sha256':converted['sha256'], 'transform':converted['transform'],
                                 'receipt_path':converted['receipt_path']}
            provenance = {'registered_asset_id':row['asset_id'], 'collection_link':COLLECTION,
                          'source_catalog':str(index), 'source_catalog_sha256':hashes.digest(index),
                          'collection_relative_path':row.get('collection_relative_path'),
                          'original_source':row.get('original_source'),
                          'original_map_records':original_maps,
                          'source_identity_basis':'registered_ambientCG_name_and_native_channel_names_not_upstream_download_hash_verification',
                          'license_evidence':'https://docs.ambientcg.com/license/',
                          'provider_evidence_reviewed_on':'2026-10-09',
                          'inventory_admission':row.get('acceptance_status'),
                          'displacement_policy':'source_retained_not_applied_to_structural_geometry'}
            if floor_role:
                scale, scale_scope = [1.0,1.0], 'engineering_one_metre_floor_mapping_not_provider_measurement'
                provenance.update(surface_finish='wood_floor' if floor_role == 'floor_dry' else 'tile_floor',
                                  use_basis='registered_floor_or_tile_category_and_native_ambientCG_material_set',
                                  floor_admission_scope='eight_qualified_distinct_sets_from_at_most_32_registered_candidates_per_floor_role')
            elif wood:
                scale, scale_scope = [.8,.8], 'provider_approximate_80cm_square_not_exact_measurement'
                provenance.update(surface_finish='engineering_continuous_wood_door_finish',
                                  use_basis='thumbnail_review_and_provider_interior_furniture_plain_smooth_tags')
            elif cloth:
                scale, scale_scope = [.3,.3], 'engineering_30cm_square_mapping_not_provider_measurement'
                provenance.update(surface_finish='engineering_opaque_fabric_wall_appearance',
                                  wall_use_basis='reviewed_white_dense_wool_appearance_not_manufacturer_wallcovering_certification')
            else:
                scale, scale_scope = [1.5,1.5], 'engineering_interior_wall_mapping_not_provider_measurement'
                provenance['surface_finish'] = 'wallpaper' if name.startswith('Wallpaper') else 'wall_finish'
            if expanded:
                asset = evidence[name]
                dimensions = [asset.get('dimensionX'), asset.get('dimensionY')]
                if all(isinstance(v, (float,int)) and v > 0 for v in dimensions):
                    scale = [v / 100 for v in dimensions]
                    scale_scope = 'provider_approximate_dimensions_cm_converted_to_metres'
                provenance.update(use_basis=use_basis, provider_tags=asset.get('tags'),
                    provider_asset_id=name,
                    provider_evidence_sha256=hashes.digest(EVIDENCE),
                    provider_evidence_reviewed_on='2026-10-13',
                    floor_admission_scope='all_evidence_qualified_registered_sets_no_numeric_cap',
                    physical_certification=False)
            descriptor={'material_id':row['asset_id'], 'role':role, 'source':'ambientCG',
                                'license_value':'CC0-1.0', 'source_url':'https://ambientcg.com/view?id='+name,
                                'paths':paths, 'expected':{**{key:record['sha256'] for key,record in original_maps.items() if key != 'displacement'}, 'normal':converted['sha256']},
                                'scale':scale, 'scale_provenance':scale_scope,
                                'normal_conversion':normal_conversion, 'provenance':provenance}
            if floor_role:
                from structural_material_selection import _item
                item=_item(**{key:value for key,value in descriptor.items() if key != 'provenance'},provenance=provenance)
                identity=tuple((key,value['sha256']) for key,value in sorted(item['channels'].items()))
                if identity in floor_contents[floor_role]:
                    raise ValueError('same_texture_content_as:'+floor_contents[floor_role][identity])
                floor_contents[floor_role][identity]=item['material_id']
                descriptor['_qualified_floor_item']=item
                floor_counts[floor_role] += 1
            descriptors.append(descriptor)
        except (OSError, ValueError, KeyError,TypeError) as error:
            rejected.append({'material_id':row.get('asset_id'), 'role':role, 'reason':str(error)})
    return descriptors, rejected
