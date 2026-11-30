import copy
import hashlib
import json
from pathlib import Path

import pytest


def catalog(tmp_path):
    source = tmp_path / 'asset.glb'
    source.write_bytes(b'fixture geometry')
    evidence = tmp_path / 'review.json'
    evidence.write_text('{"scope":"geometry review"}')
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    row = dict(asset_id='fixture:counter', category='kitchen_counter',
               canonical_path=str(source), runtime_path=str(source),
               asset_sha256=sha(source), runtime_sha256=sha(source),
               dimensions_m=[.45,.61,.9], canonical_front_axis='-Y',
               canonical_transform=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1],
               reviewed_installation='floor',
               evidence=[dict(path=str(evidence), sha256=sha(evidence),
                   roles=['source_identity','canonical_geometry','front','installation'])])
    path = tmp_path / 'catalog.json'
    path.write_text(json.dumps(dict(schema='rhg.kitchen-completion-catalog.v1', assets=[row])))
    return path, row


def test_catalog_verifies_source_and_evidence_bytes(tmp_path):
    from kitchen_completion_assets import load_catalog
    path, row = catalog(tmp_path)
    rows, receipt = load_catalog(path)
    assert rows[0]['asset_id'] == row['asset_id']
    assert receipt['source_and_evidence_hashes_verified'] is True
    assert receipt['structural_qualification_claimed'] is False
    Path(row['runtime_path']).write_bytes(b'changed geometry')
    with pytest.raises(ValueError, match='hash'):
        load_catalog(path)


def test_front_and_mount_cannot_be_guessed_from_category(tmp_path):
    from kitchen_completion_assets import load_catalog
    path, row = catalog(tmp_path)
    row['evidence'][0]['roles'].remove('installation')
    path.write_text(json.dumps(dict(schema='rhg.kitchen-completion-catalog.v1', assets=[row])))
    with pytest.raises(ValueError, match='installation'):
        load_catalog(path)


def test_scaled_source_transform_and_stale_evidence_rejected(tmp_path):
    from kitchen_completion_assets import load_catalog
    path, row = catalog(tmp_path)
    scaled = copy.deepcopy(row)
    scaled['canonical_transform'][0] = 2
    path.write_text(json.dumps(dict(schema='rhg.kitchen-completion-catalog.v1', assets=[scaled])))
    with pytest.raises(ValueError, match='rigid'):
        load_catalog(path)
    path.write_text(json.dumps(dict(schema='rhg.kitchen-completion-catalog.v1', assets=[row])))
    Path(row['evidence'][0]['path']).write_text('changed review')
    with pytest.raises(ValueError, match='hash'):
        load_catalog(path)


def test_command_is_reusable_cli_without_shell_interpolation(tmp_path):
    from run_kitchen_completion import build_command
    command = build_command('/some/Blender', '/a/tree', '/a/source', '/a/out', '/a/catalog.json')
    assert command[:2] == ['/some/Blender', '--background']
    assert '--python-exit-code' in command
    assert command[-2:] == ['--catalog', '/a/catalog.json']
    assert '--output' in command and '--scene' in command
