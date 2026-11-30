import copy
import pytest
from residential_profile import load_profile

def test_validation_nested():
    from residential_profile import validate_profile
    for path,value in [(('screens','work_surface'),[True,3]),(('room_rules','bedroom'),None),(('scoring','sofa_tv_angle'),float('nan'))]:
        p=load_profile();p.pop('config_sha256');p[path[0]][path[1]]=value
        with pytest.raises(ValueError):validate_profile(p)
