"""Unit fixtures: installation context must not poison source rejection memory."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_installation_contracts as fixture_helpers
from installation_contracts import bind_installation_contracts
from dynamic_selection import prepare_dynamic_domains

class InstallationContextTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        env = patch.dict(os.environ, RHG_INSTALLATION_CONTEXT_BLOCK='1')
        env.start(); self.addCleanup(env.stop)

    def fixture(self, *, mode='wall', extra=False):
        catalog=fixture_helpers.InstallationContractsTests.catalog(self, {'counter':'floor','child':mode})
        request=dict(entities=[dict(entity_id='counter', category='sink', role='sink', room_id='bath'),
                              dict(entity_id='child', category='mirror', role='mirror', room_id='bath',
                                   requirements=dict(native_asset_required=True, saved_layout_required=True,
                                                     best_effort_furnishing=True))],
                     furniture=[dict(entity_id='counter'),dict(entity_id='child')],relations=[],
                     collision_admission_policy='source_solid_v1')
        if extra:
            request['entities'].append(dict(entity_id='other',category='toilet',role='toilet',room_id='bath'))
            request['furniture'].append(dict(entity_id='other'))
        spec=dict(rooms=[dict(room_id='bath',bounds_m=[0.,0.,3.,3.])],style={})
        return request,spec,catalog

    def bind_request(self, request, catalog):
        request=copy.deepcopy(request)
        for r in request['furniture']:
            r.update(candidate_record_ids=[r['entity_id']] if r['entity_id'] in catalog else [],
                     candidate_asset_ids=[r['entity_id']] if r['entity_id'] in catalog else [])
        return request

    def run_controller(self, request, spec, catalog, *, no_child=False):
        events=[];path=self.root/'run';path.mkdir()
        def retrieve(index, needs, **kw):
            entries=[]
            for need in needs:
                eid=need['entity_id'];ids=[] if (no_child and eid=='child') or eid in need.get('exclude_asset_ids',[]) else [eid]
                hits=[dict(asset_id=aid,raw_record_sha256='raw-'+aid,raw_record_json='{}',
                           style_status='style_not_requested') for aid in ids]
                entries.append(dict(entity_id=eid,ranked_assets=copy.deepcopy(hits),hits=hits,
                                    full_match_count=len(ids),status='candidates_found' if ids else 'no_candidates'))
            return dict(status='ok',errors=[],needs=entries)
        def bind(runtime, source):
            return self.bind_request(source,catalog),dict(passed=True,empty_entities=[])
        def activate(runtime, rows, output):
            events.append([r['asset_id'] for r in rows])
            for r in rows:catalog[r['asset_id']]=dict(asset_id=r['asset_id'],dimensions_m=[.7,.4,.8])
            return dict(status='completed',assets=[dict(asset_id=r['asset_id'],entity_id=r['entity_id'],
                         activation_status='prepared',candidate_key=r['asset_id']) for r in rows])
        _,result,report=prepare_dynamic_domains(dict(annotation_index='fixture.sqlite'),request,spec,path,
            seed=1,max_rounds=5,retrieve=retrieve,bind=bind,load_catalog=lambda runtime:catalog,
            activate=activate,qualify=lambda *args:None)
        return result,report,events,path

    def test_missing_anchor_pending_without_rejecting_or_accepting_source(self):
        request,_,catalog=self.fixture();request=self.bind_request(request,catalog);before=copy.deepcopy(request)
        out,report=bind_installation_contracts(request,catalog)
        self.assertFalse(report['passed']);self.assertFalse(report['candidate_rejections'])
        self.assertEqual(report['pending_entity_ids'],['child'])
        row=report['pending_dependencies'][0]
        self.assertEqual(row['reason'],'installation_parent_wall_anchor_missing')
        self.assertEqual(row['parent_entity_ids'],['counter'])
        self.assertEqual(row['status'],'pending_parent_layout_context')
        self.assertEqual(row['record_id'],'child')
        self.assertEqual(out['furniture'][1]['candidate_record_ids'],[])
        self.assertEqual(request,before)
        self.assertNotIn('wall_anchor',out['entities'][1])

    def test_same_source_retries_after_parent_context_is_supplied(self):
        request,_,catalog=self.fixture();request=self.bind_request(request,catalog)
        _,first=bind_installation_contracts(request,catalog)
        request['entities'][0]['wall_anchor']='E'
        out,second=bind_installation_contracts(request,catalog)
        self.assertEqual(first['pending_entity_ids'],['child'])
        self.assertTrue(second['passed']);self.assertEqual(out['furniture'][1]['candidate_record_ids'],['child'])
        self.assertEqual(out['entities'][1]['wall_anchor'],'E')
        self.assertFalse(out['entities'][1]['furnishing_installation']['physical_qualified'])

    def test_existing_explicit_child_anchor_is_still_respected(self):
        request,_,catalog=self.fixture();request['entities'][1].update(wall_anchor='W', supported_by_entity_id='counter')
        out,report=bind_installation_contracts(self.bind_request(request,catalog),catalog)
        self.assertTrue(report['passed']);self.assertEqual(out['entities'][1]['wall_anchor'],'W')

    def test_invalid_source_installation_is_hard_rejected_before_context(self):
        request,_,catalog=self.fixture(mode='ceiling')
        out,report=bind_installation_contracts(self.bind_request(request,catalog),catalog)
        self.assertFalse(report['passed']);self.assertFalse(report['pending_dependencies'])
        self.assertEqual(report['candidate_rejections'][0]['reason'],'installation_type_ceiling_unsupported_for_mirror')

    def test_missing_source_pointer_is_hard_rejected_before_context(self):
        request,_,catalog=self.fixture();catalog['child'].pop('source_attribute_release')
        _,report=bind_installation_contracts(self.bind_request(request,catalog),catalog)
        self.assertFalse(report['pending_dependencies'])
        self.assertEqual(report['candidate_rejections'][0]['reason'],'source_installation_evidence_unavailable')

    def test_by_default_the_unmet_parent_context_is_a_recorded_gap_not_a_stop(self):
        request,spec,catalog=self.fixture()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('RHG_INSTALLATION_CONTEXT_BLOCK', None)
            result,report,events,path=self.run_controller(request,spec,catalog)
        self.assertNotEqual(report['status'],'installation_context_blocked')
        self.assertNotIn('installation_context_blocked',report)

    def test_no_actionable_preparation_stops_without_projection_or_reprepare(self):
        request,spec,catalog=self.fixture()
        with patch('furnishing_fulfillment.project_available_furnishing',side_effect=AssertionError('must not project context block')):
            result,report,events,path=self.run_controller(request,spec,catalog)
        self.assertEqual(report['status'],'installation_context_blocked')
        self.assertFalse(report['passed']);self.assertEqual(events,[]);self.assertEqual(len(report['rounds']),1)
        self.assertNotIn('child',report['excluded_by_need'].get('child',[]))
        self.assertNotIn('fulfillment',report)
        self.assertEqual([e['entity_id'] for e in result['entities']],['counter','child'])
        audit=json.loads((path/'dynamic_selection/round_01/selection_audit.json').read_text())
        self.assertEqual(audit['installation_candidate_rejections'],[])
        self.assertEqual(audit['installation_pending_dependencies'][0]['reason'],'installation_parent_wall_anchor_missing')

    def test_other_actionable_preparation_runs_before_terminal_context_block(self):
        request,spec,catalog=self.fixture(extra=True)
        _,report,events,_=self.run_controller(request,spec,catalog)
        self.assertEqual(events,[['other']])
        self.assertEqual(len(report['rounds']),2)
        self.assertEqual(report['status'],'installation_context_blocked')
        self.assertFalse(report['passed'])
        self.assertNotIn('child',report['attempted_asset_ids'])
        self.assertNotIn('child',report['excluded_by_need'].get('child',[]))

    def test_true_candidate_exhaustion_keeps_previous_stop_reason(self):
        request,spec,catalog=self.fixture();catalog.pop('child')
        _,report,events,_=self.run_controller(request,spec,catalog,no_child=True)
        self.assertNotEqual(report['status'],'installation_context_blocked')
        self.assertEqual(report['status'],'ready_for_native_layout_with_recorded_gaps')
        self.assertEqual(events,[])

    def test_source_installation_failure_still_excludes_candidate(self):
        request,spec,catalog=self.fixture(mode='ceiling')
        _,report,events,_=self.run_controller(request,spec,catalog)
        self.assertNotEqual(report['status'],'installation_context_blocked')
        self.assertIn('child',report['excluded_by_need']['child'])
        self.assertTrue(report['rounds'][0]['installation_contracts']['candidate_rejections'])
        self.assertEqual(events,[])

    def test_placeholder_size_failure_still_excludes_source(self):
        request,spec,catalog=self.fixture()
        request['entities'][1]['procedural_placeholder']=dict(dimensions_m=[2.,.4,.8],tolerance_m=.05)
        _,report,events,_=self.run_controller(request,spec,catalog)
        self.assertNotEqual(report['status'],'installation_context_blocked')
        self.assertEqual(events,[])
        self.assertTrue(report['rounds'][0]['placeholder_dimension_rejections'])

    def test_fixed_source_pin_is_preserved_during_context_block(self):
        request,spec,catalog=self.fixture();request['furniture'][1].update(asset_id='child',record_id='child')
        result,report,events,_=self.run_controller(request,spec,catalog)
        self.assertEqual(report['status'],'installation_context_blocked')
        self.assertEqual(result['furniture'][1]['asset_id'],'child')
        self.assertEqual(result['furniture'][1]['record_id'],'child')
        self.assertEqual(events,[])

if __name__=='__main__':unittest.main()
