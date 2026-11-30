"""Offline provider evidence and conservative architectural appearance admission.

Tags support an appearance use, never slip resistance or construction certification.
Unknown uploaded presets remain in the rejection ledger, without loading Blender.
"""
import hashlib
import json
from pathlib import Path

EVIDENCE = Path(__file__).with_name('ambientcg_evidence.json')


def load_evidence():
    return json.loads(EVIDENCE.read_text())['assets']


def admitted_role(row, evidence):
    name = row.get('blender_material_name', '')
    if not row.get('source_kind', '').startswith('ambientCG'):
        return None, 'source_and_license_not_established_for_uploaded_preset'
    asset = evidence.get(name)
    if not asset or asset.get('assetId') != name or asset.get('dataType') != 'Material':
        return None, 'official_material_identity_not_in_frozen_evidence'
    tags = set(asset.get('tags') or [])
    if name == 'Wood033':
        return None, 'preview_review_20261013_visible_open_seams_unsuitable_continuous_door_veneer'
    # Existing damaged wallpaper remains an intentional appearance variation.
    if row.get('category') == 'wall' and name.startswith(('Wallpaper', 'PaintedPlaster', 'Plaster', 'Paint')):
        return 'interior_wall', 'registered_wall_and_official_material_identity'
    if name == 'Fabric032':
        return 'interior_wall', 'previously_reviewed_opaque_wallcloth_appearance'
    adverse = {'outdoor', 'pavement', 'roof', 'moss', 'mold', 'damaged', 'broken', 'rotten'}
    if tags & adverse:
        return None, 'architectural_use_excluded_tags:' + ','.join(sorted(tags & adverse))
    if name.startswith('WoodFloor') and ('floor' in tags or 'flooring' in tags):
        return 'floor_dry', 'official_wood_floor_tags'
    if name.startswith(('Tiles', 'Terrazzo')):
        if 'floor' in tags or 'flooring' in tags or name.startswith('Terrazzo'):
            return 'floor_wet', 'official_tile_floor_or_terrazzo_appearance_not_wet_slip_certification'
        if 'wall' in tags and ('kitchen' in tags or 'bathroom' in tags or 'interior' in tags):
            return 'interior_wall', 'official_interior_wall_tile_tags'
    if name.startswith('Wood') and not name.startswith(('WoodFloor', 'WoodSiding')):
        if 'smooth' in tags and not tags & {'rough', 'planks', 'bark', 'cracks', 'cracked'}:
            return 'door_family', 'official_smooth_wood_engineering_door_veneer_appearance'
    if name.startswith('PaintedBricks') and 'wall' in tags and tags & {'smooth', 'clean'}:
        return 'interior_wall', 'official_clean_painted_wall_tags'
    return None, 'intended_structural_use_not_established'


def decoded_content_identity(item):
    """Deduplicate decoded pixels too, so metadata/re-encoding adds no variants."""
    from PIL import Image
    result = {}
    for name, channel in sorted(item['channels'].items()):
        with Image.open(channel['source_path']) as image:
            image = image.convert('RGB')
            digest = hashlib.sha256(str(image.size).encode())
            digest.update(image.tobytes())
            result[name] = digest.hexdigest()
    return hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
