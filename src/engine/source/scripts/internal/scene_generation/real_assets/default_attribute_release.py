"""Resolve the code-pinned attribute release for new joint generation jobs."""
import hashlib
import json
from pathlib import Path


def resolve(root):
    pin = json.loads((Path(root)/'configs/asset_attributes.release.json').read_text())
    if pin.get('schema') != 'rhg.default_attribute_release.v1':
        raise ValueError('Unsupported default attribute release pin')
    path = Path(pin['delivery_path'])
    if not path.is_file():
        raise FileNotFoundError('Default attribute release is unavailable: '+str(path)+
                                '; install this sealed release or supply --attribute-release explicitly')
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pin['delivery_sha256']:
        raise ValueError('Default attribute delivery differs from the code-pinned release')
    if json.loads(data).get('release') != pin['release']:
        raise ValueError('Default attribute release identity differs')
    if pin.get('release_set_path'):
        release_set=Path(pin['release_set_path'])
        if hashlib.sha256(release_set.read_bytes()).hexdigest()!=pin['release_set_sha256']:
            raise ValueError('Default attribute release set differs from the code pin')
        return str(release_set.resolve())
    return str(path.resolve())


def preparation_configuration(root):
    """Bind the default source pool to the same code-pinned attribute revision."""
    pin=json.loads((Path(root)/'configs/asset_attributes.release.json').read_text())
    prepared=pin.get('prepared_source_configuration')
    if not prepared:return {}
    resolve(root)
    from stage_checkpoint import HashMemo
    memo=HashMemo()
    for path,expected in prepared['files'].items():
        if memo.digest(path)!=expected:
            raise ValueError('Default prepared source input changed: '+path)
    allowed={'prepared_asset_pool','supplemental_prepared_pool','source_candidates',
             'annotation_index','annotation_snapshot','annotation_sha256',
             'annotation_delivery_receipt','annotation_delivery_receipt_sha256',
             'prepared_support_surfaces','prepared_floor_body_geometry',
             'native_articulation_catalog','native_articulation_catalog_sha256',
             'mdl_search_paths'}
    if set(prepared['configuration'])-allowed:
        raise ValueError('Unsupported prepared source configuration field')
    return dict(prepared['configuration'])
