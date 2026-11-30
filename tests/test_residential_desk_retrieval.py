"""Residential desk soft discovery preferences on a real native-schema SQLite DB."""
import copy
import json
import sqlite3
import sys
from pathlib import Path
import pytest
import test_dynamic_retrieval as existing
sys.path.insert(0,str((Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'))
from dynamic_selection import retrieval_needs
from test_furnishing_suitability import scene


@pytest.fixture
def db():
    helper=existing.DynamicRetrievalTests(methodName='runTest');helper.setUp()
    try:yield helper
    finally:helper.doCleanups()


def need(enabled=True):
    request,spec=scene('desk','master')
    if enabled:
        spec['constraints']={'furnishing':{'quantity_program':{'residential_profile':{'name':'balanced_visual_v1'}}}}
    before=copy.deepcopy((request,spec));result=retrieval_needs(request,spec)[0]
    assert (request,spec)==before
    return result


def add_desks(db,**metadata):
    db.add('console',dims=(1.2,.36,.81),category='desk',**metadata)
    db.add('desk',dims=(1.2,.60,.75),category='desk',**metadata)


def test_residential_depth_and_height_are_discovery_preferences_not_hard_limits():
    n=need()
    assert n.get('residential_desk_preference') is True
    assert n['size_preferences']['min_depth_m']==.5
    assert n['size_preferences']['target_depth_m']==.6
    assert 'min_height_m' not in n and 'min_depth_m' not in n


def test_real_sqlite_prefers_usable_depth_and_retains_console_as_backup(db):
    add_desks(db)
    report=db.run_need([need()],seed=17,batch_size=1)['needs'][0]
    assert report['available_count']==2 and len(report['hits'])==1
    assert [r['asset_id'] for r in report['ranked_assets']]==['desk','console']
    assert report['hits'][0]['asset_id']=='desk'
    a,b=report['ranked_assets']
    assert a['score']<b['score']
    assert a['residential_desk_fit']['depth_m']==.6
    assert b['residential_desk_fit']['height_m']==.81
    assert report['hits'][0]['admitted'] is False


def test_unmarked_request_preserves_equal_width_old_scores(db):
    add_desks(db);n=need(False)
    assert 'residential_desk_preference' not in n
    report=db.run_need([n],seed=17)['needs'][0]
    assert len({r['score'] for r in report['ranked_assets']})==1
    assert all('residential_desk_fit' not in r for r in report['ranked_assets'])


def test_pin_and_candidate_domain_remain_authoritative(db):
    add_desks(db)
    for pin in ({'asset_id':'console'},{'candidate_asset_ids':['console']}):
        n=dict(need(),**pin)
        report=db.run_need([n],batch_size=1)['needs'][0]
        assert [r['asset_id'] for r in report['ranked_assets']]==['console']


def test_preview_dimensions_stay_unknown_and_do_not_rank_desk_depth(db):
    add_desks(db,canonical_transform_scope='offline_preview')
    report=db.run_need([need()],seed=17)['needs'][0]
    assert len({r['score'] for r in report['ranked_assets']})==1
    for row in report['ranked_assets']:
        fit=row['residential_desk_fit']
        assert fit['status']=='metadata_frame_unknown'
        assert fit['depth_m'] is None and fit['height_m'] is None
        assert fit['penalty']==0 and row['dimensional_fit_verified'] is False


def set_front(db, front):
    with sqlite3.connect(db.path) as con:
        for aid,raw in con.execute('SELECT asset_id,record_json FROM annotations').fetchall():
            record=json.loads(raw);record['canonical_front_axis']=front
            con.execute('UPDATE annotations SET record_json=? WHERE asset_id=?',(json.dumps(record),aid))


def test_depth_follows_canonical_front_x_not_sorted_dimensions(db):
    db.add('console',dims=(.36,1.2,.81),category='desk')
    db.add('desk',dims=(.60,1.2,.75),category='desk')
    set_front(db,'+X')
    report=db.run_need([need()],batch_size=1)['needs'][0]
    assert report['hits'][0]['asset_id']=='desk'
    assert report['hits'][0]['residential_desk_fit']['depth_m']==.6


def test_unknown_front_does_not_invent_depth(db):
    db.add('source',dims=(1.2,.36,.75),category='desk')
    set_front(db,None)
    row=db.run_need([need()])['needs'][0]['hits'][0]
    assert row['residential_desk_fit']['depth_m'] is None
    assert row['residential_desk_fit']['depth_status']=='metadata_front_unknown'


def test_invalid_soft_dimensions_fail_explicitly(db):
    add_desks(db);n=need();n['size_preferences']['min_depth_m']=-1
    report=existing.retrieval.retrieve_candidates(db.path,[n])
    assert report['status']=='failed' and 'invalid_residential_desk_preference' in str(report['errors'])
