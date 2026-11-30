"""Discovery families remain independent from native source qualification."""
from contextlib import contextmanager
import sqlite3
import test_dynamic_retrieval as fixtures
import dynamic_retrieval as retrieval

@contextmanager
def catalog():
    fixture=fixtures.DynamicRetrievalTests(methodName='runTest')
    fixture.setUp()
    fixture.need.update(role='vanity', entity_id='wash_storage')
    try:yield fixture
    finally:fixture.doCleanups()

def scope(fixture, rows):
    with sqlite3.connect(fixture.path) as db:
        db.execute('CREATE TABLE style_role_candidates(style_id TEXT,role TEXT,asset_id TEXT,membership_status TEXT)')
        db.executemany('INSERT INTO style_role_candidates VALUES(?,?,?,?)',rows)
    fixture.need['domain_style_ids']=['modern']

def ids(fixture):
    return {h['asset_id'] for h in fixture.run_need()['needs'][0]['hits']}

def test_bathroom_vanity_is_discovered_without_admission_claim():
    with catalog() as f:
        f.add('wash-unit',category='bathroom_vanity')
        report=f.run_need()
        assert {h['asset_id'] for h in report['needs'][0]['hits']}=={'wash-unit'}
        assert report['raw_hits_are_admitted'] is False
        assert report['scope']=='full_sqlite_request_driven'

def test_vanity_table_label_is_not_promoted_to_wash_storage():
    with catalog() as f:
        f.add('dressing-unit',category='vanity_table')
        assert ids(f)==set()

def test_generic_cabinet_does_not_become_a_vanity():
    assert 'vanity' not in retrieval._matching_roles('cabinet')
    assert 'vanity' not in retrieval._matching_roles('kitchen_cabinet')

def test_vanity_mirror_is_not_promoted_to_supporting_vanity():
    assert 'vanity' not in retrieval._matching_roles('vanity_mirror')
    assert 'vanity' not in retrieval._matching_roles('mirror')

def test_scoped_old_index_role_labels_resolve_vanity_family():
    with catalog() as f:
        f.add('wash-unit',category='bathroom_vanity')
        scope(f,[('modern','bathroom_vanity','wash-unit','verified')])
        assert ids(f)=={'wash-unit'}

def test_scoped_vanity_family_does_not_cross_style_boundary():
    with catalog() as f:
        f.add('modern-unit',category='bathroom_vanity')
        f.add('industrial-unit',category='bathroom_vanity')
        scope(f,[('modern','bathroom_vanity','modern-unit','verified'),('industrial','bathroom_vanity','industrial-unit','verified')])
        assert ids(f)=={'modern-unit'}

def test_scoped_explicit_asset_pin_is_preserved_across_family_labels():
    with catalog() as f:
        f.add('first',category='bathroom_vanity')
        f.add('second',category='bathroom_vanity')
        scope(f,[('modern','bathroom_vanity','first','verified'),('modern','bathroom_vanity','second','verified')])
        f.need['asset_id']='second'
        assert ids(f)=={'second'}

def test_family_discovery_still_applies_proven_dimension_limits():
    with catalog() as f:
        f.add('oversized',category='bathroom_vanity',dims=(8,2,1))
        assert ids(f)==set()
