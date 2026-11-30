import json
from pathlib import Path
import pytest
from marked_decoration import plant_bounds, validate_placements

ROOT=(Path(__file__).resolve().parents[1] / 'src')
PARENT=ROOT.parent / 'tests/fixtures/marked_decoration_parent.json'

def parent_manifest():
    # The recorded house is RPLAN-derived and is not distributed.
    if not PARENT.is_file():
        pytest.skip('RPLAN-derived fixture is not distributed: ' + PARENT.name)
    return json.loads(PARENT.read_text())

def test_real_marked_positions_fit_current_house():
    cfg=json.loads((ROOT/'marked_decoration.json').read_text())
    manifest=parent_manifest()
    rows=validate_placements(cfg,manifest,[])
    assert len(rows)==5 and len({r['entity_id'] for r in rows})==5
    assert all(r['uniform_scale']==1 for r in rows)

def test_plant_rejected_inside_opening_motion_envelope():
    cfg=json.loads((ROOT/'marked_decoration.json').read_text())
    manifest=parent_manifest()
    cfg['plants']=cfg['plants'][:1]
    b=plant_bounds(cfg['plants'][0],cfg['assets'][cfg['plants'][0]['asset_id']])
    with pytest.raises(ValueError,match='door'):
        validate_placements(cfg,manifest,[dict(door_id='test-door',bounds_xyz_m=b)])

def test_plant_cannot_be_added_through_furniture():
    cfg=json.loads((ROOT/'marked_decoration.json').read_text())
    manifest=parent_manifest()
    cfg['plants']=cfg['plants'][:1];cfg['plants'][0]['bbox_center_xy_m']=[1.,9.]
    with pytest.raises(ValueError,match='furniture'):
        validate_placements(cfg,manifest,[])
