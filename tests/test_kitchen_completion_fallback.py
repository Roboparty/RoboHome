import json
from pathlib import Path
import pytest


def policy():
    import kitchen_completion_fallback as f
    return f


def test_optional_geometry_reopens_core_and_preserves_rejected_files(tmp_path):
    f=policy();out=tmp_path/'result';calls=[]
    def build(core_only=False,fallback_reason=None):
        calls.append(core_only);out.mkdir()
        if not core_only:
            (out/'mesh.json').write_text('{"passed":false}')
            raise f.OptionalGeometryFailure('wall support',{'entity_id':'upper'})
        assert fallback_reason['reason']=='wall support'
        (out/'receipt.json').write_text('{"passed":true}')
        return 'core'
    verified=[]
    assert f.run_with_fallback(build,out,lambda:verified.append(True))=='core'
    assert calls==[False,True] and len(verified)==1
    rejected=tmp_path/'result.rejected'
    assert json.loads((rejected/'mesh.json').read_text())['passed'] is False
    assert json.loads((rejected/'rejection.json').read_text())['status']=='rejected'
    assert not (out/'mesh.json').exists()


def test_integrity_failure_never_retries(tmp_path):
    f=policy();calls=[]
    def build(**kwargs):
        calls.append(kwargs);raise ValueError('source hash mismatch')
    with pytest.raises(ValueError,match='source hash'):
        f.run_with_fallback(build,tmp_path/'out',lambda:None)
    assert len(calls)==1


def test_integrity_change_before_fallback_never_retries(tmp_path):
    f=policy();calls=[]
    def build(**kwargs):
        calls.append(kwargs);raise f.OptionalGeometryFailure('geometry',{})
    def verify():raise ValueError('source changed')
    with pytest.raises(ValueError,match='source changed'):
        f.run_with_fallback(build,tmp_path/'out',verify)
    assert len(calls)==1


def test_failed_core_is_not_retried_or_reported_success(tmp_path):
    f=policy();calls=[]
    def build(**kwargs):
        calls.append(kwargs);raise f.OptionalGeometryFailure('bad support',{})
    with pytest.raises(f.OptionalGeometryFailure):
        f.run_with_fallback(build,tmp_path/'out',lambda:None)
    assert len(calls)==2


def test_existing_rejected_evidence_is_not_overwritten(tmp_path):
    f=policy();out=tmp_path/'out';(tmp_path/'out.rejected').mkdir()
    with pytest.raises(ValueError,match='exists'):
        f.run_with_fallback(lambda **kw:pytest.fail('must not build'),out,lambda:None)


def test_core_layout_uses_original_pose_and_omits_every_catalog_asset():
    f=policy();m={'floor_plan':{'rooms':[{'room_id':'k','room_type':'kitchen'}]},'entities':[{'room_id':'k','entity_id':'core','center_xy_m':[1,2]},{'room_id':'b','entity_id':'bed'}]}
    layout=f.core_layout(m,[{'asset_id':'upper'}],{'reason':'no support'})
    assert layout['added_entities']==[]
    assert layout['existing_entities']==m['entities'][:1]
    layout['existing_entities'][0]['center_xy_m'][0]=99
    assert m['entities'][0]['center_xy_m']==[1,2]
    assert layout['omissions'][0]['asset_id']=='upper'
    assert layout['metrics']['new_function_counts']['upper_cabinet']==0
