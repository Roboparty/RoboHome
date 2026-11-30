"""Adaptive wardrobe size preferences precede default appearance, not admission."""
import pytest
import test_dynamic_retrieval as existing

@pytest.fixture
def db():
    h=existing.DynamicRetrievalTests(methodName='runTest');h.setUp()
    h.add('small',dims=(1.6,.6,2.1),category='wardrobe',colors=['white'])
    h.add('wide',dims=(2.8,.6,2.1),category='wardrobe',colors=['brown'])
    try:yield h
    finally:h.doCleanups()

def need(**extra):
    return dict(entity_id='wardrobe',role='wardrobe',target_width_m=2.8,
                room_dimensions_m=[4,4,3],style_policy='soft',
                style_preferences={'colors':['white']},adaptive_wardrobe_preference=True,**extra)

def test_size_precedes_default_appearance(db):
    report=db.run_need([need()],seed=17,batch_size=1)['needs'][0]
    assert [h['asset_id'] for h in report['ranked_assets']]==['wide','small']
    assert report['hits'][0]['admitted'] is False

def test_opt_out_keeps_default_appearance_order(db):
    n=need();n.pop('adaptive_wardrobe_preference')
    assert db.run_need([n])['needs'][0]['ranked_assets'][0]['asset_id']=='small'

@pytest.mark.parametrize('constraint',[{'asset_id':'small'},{'candidate_asset_ids':['small']},{'explicit_appearance':{'colors':['white']}}])
def test_explicit_domains_and_appearance_remain_authoritative(db,constraint):
    assert [h['asset_id'] for h in db.run_need([need(**constraint)])['needs'][0]['ranked_assets']]==['small']


def test_public_adaptive_need_enables_size_ordering():
    from dynamic_selection import retrieval_needs
    request=dict(entities=[dict(entity_id='w',room_id='master',role='wardrobe',category='wardrobe')],
                 furniture=[dict(entity_id='w')],search={'residential_soft_layout':{'adaptive_relations':True}})
    spec=dict(rooms=[dict(room_id='master',room_type='master_bedroom',bounds_m=[0,0,4.2,4.8])],style={})
    n=retrieval_needs(request,spec)[0]
    assert n['adaptive_wardrobe_preference'] is True
    assert n['size_preferences']['target_width_m']==2.8

def test_wall_run_overshoot_is_soft_cost_and_keeps_wide_backup(db):
    n=need();n.update(target_width_m=2.3,size_preferences={'max_width_m':2.3})
    report=db.run_need([n],seed=17)['needs'][0]
    assert [h['asset_id'] for h in report['ranked_assets']]==['small','wide']
    fit=report['ranked_assets'][1]['adaptive_wardrobe_fit']
    assert fit['width_m']==2.8
    assert fit['wall_run_overshoot_m']==pytest.approx(.5)
    assert fit['penalty']==pytest.approx(.5/2.3)
    assert fit['hard_filter'] is False

def test_unknown_frame_does_not_claim_wall_run_overshoot(db):
    db.add('preview',dims=(3.2,.6,2.1),category='wardrobe',canonical_transform_scope='offline_preview')
    n=need();n.update(target_width_m=2.3,size_preferences={'max_width_m':2.3})
    rows=db.run_need([n])['needs'][0]['ranked_assets']
    fit=next(h for h in rows if h['asset_id']=='preview')['adaptive_wardrobe_fit']
    assert fit['width_m'] is None and fit['penalty']==0.

def test_soft_wall_cap_does_not_remove_explicit_wide_pin(db):
    n=need(asset_id='wide');n.update(target_width_m=2.3,size_preferences={'max_width_m':2.3})
    rows=db.run_need([n])['needs'][0]['ranked_assets']
    assert [h['asset_id'] for h in rows]==['wide']
    assert rows[0]['adaptive_wardrobe_fit']['penalty']>0

def test_canonical_front_unknown_uses_labeled_long_side_proxy(db):
    import json
    import sqlite3
    with sqlite3.connect(db.path) as con:
        for aid,raw in con.execute('SELECT asset_id,record_json FROM annotations').fetchall():
            record=json.loads(raw);record.pop('canonical_front_axis')
            con.execute('UPDATE annotations SET record_json=? WHERE asset_id=?',(json.dumps(record),aid))
    n=need();n.update(target_width_m=2.3,size_preferences={'max_width_m':2.3})
    rows=db.run_need([n],seed=17)['needs'][0]['ranked_assets']
    assert [h['asset_id'] for h in rows]==['small','wide']
    fit=rows[1]['adaptive_wardrobe_fit']
    assert fit['status']=='canonical_long_side_front_unknown_proxy'
    assert fit['width_m'] is None
    assert fit['ranking_width_m']==2.8
    assert fit['penalty']==pytest.approx(.5/2.3)
    assert fit['hard_filter'] is False
