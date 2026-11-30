import copy
import sys
from pathlib import Path
from unittest.mock import patch
import pytest
sys.path.insert(0,str((Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'))
from joint_layout import relation_errors


def poses():
    parent=dict(entity_id='counter',role='counter',category='kitchen_counter',center_xy_m=[0,0],base_z_m=0,yaw_deg=0,dimensions_m=[2,1,1],native_kitchen_pair={'role':'parent'})
    child=dict(entity_id='sink',layout_slot_id='kitchen_sink',role='sink',category='sink',supported_by_entity_id='counter',center_xy_m=[0,0],base_z_m=.8,yaw_deg=0,dimensions_m=[.5,.5,.2],native_kitchen_pair={'role':'child'})
    return {'counter':parent,'sink':child}


@pytest.mark.parametrize('change',[None,'parent','xy','z','yaw','uncertified','scale'])
def test_inset_requires_certified_pair_and_exact_pose(change):
    rows=poses();child=rows['sink']
    if change=='parent':child['supported_by_entity_id']='other'
    if change=='xy':child['center_xy_m']=[.1,0]
    if change=='z':child['base_z_m']=.7
    if change=='yaw':child['yaw_deg']=10
    if change=='uncertified':child.pop('native_kitchen_pair')
    if change=='scale':child['uniform_scale']=.9
    with patch('native_kitchen_contract.native_child_pose',return_value=dict(center_xy_m=[0,0],base_z_m=.8,yaw_deg=0)):
        errors=relation_errors(rows,[dict(kind='inset',subject='sink',object='counter')])
    assert bool(errors)==(change is not None)


def test_inset_mismatched_certificate_rejected_and_unknown_still_fails():
    with patch('native_kitchen_contract.native_child_pose',return_value=None):
        assert relation_errors(poses(),[dict(kind='inset',subject='sink',object='counter')])
    with pytest.raises(ValueError,match='Unsupported relation'):
        relation_errors(poses(),[dict(kind='unknown',subject='sink',object='counter')])
