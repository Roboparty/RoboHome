import copy
import json
import tempfile
import unittest
from pathlib import Path

from dynamic_selection import prepare_dynamic_domains, retrieval_needs
from furnishing_fulfillment import fingerprint
from test_dynamic_selection import fixture, discovery


class SelectionRecoveryTests(unittest.TestCase):
    def run_selection(self, original, spec, recovery, installation_bind=None):
        catalog = {a: dict(asset_id=a, dimensions_m=[2.7, .9, .9])
                   for a in ('old', 'new', 'next')}
        def bind(runtime, request):
            result = copy.deepcopy(request)
            for row in result['furniture']:
                row.update(candidate_record_ids=list(catalog), candidate_asset_ids=list(catalog))
            return result, {'passed': True}
        with tempfile.TemporaryDirectory() as directory:
            return prepare_dynamic_domains({'annotation_index': 'unused'}, original, spec,
                Path(directory), seed=1, recovery=recovery, installation_bind=installation_bind,
                retrieve=lambda *args, **kw: discovery(('old', 'new', 'next'), ('old', 'new', 'next')),
                bind=bind, load_catalog=lambda rt: catalog, qualify=lambda *args: None,
                activate=lambda *args: None)

    def state(self, request, spec, **fields):
        return dict(request_fingerprint=fingerprint([request, spec]),
                    excluded_by_need={}, retained_records={}, **fields)

    def test_layout_feedback_advances_the_same_entity_pool(self):
        request, spec, _ = fixture()
        state = self.state(request, spec)
        state['excluded_by_need'] = {'sofa': ['old', 'new']}
        _, result, report = self.run_selection(request, spec, state)
        self.assertTrue(report['passed'], report)
        self.assertEqual(result['furniture'][0]['candidate_asset_ids'], ['next'])
        self.assertEqual(report['excluded_by_need']['sofa'], ['new', 'old'])

    def test_unaffected_selection_stays_on_exact_prepared_record(self):
        request, spec, _ = fixture()
        state = self.state(request, spec)
        state['retained_records'] = {'sofa': {'asset_id': 'new', 'record_ids': ['new']}}
        _, result, report = self.run_selection(request, spec, state)
        self.assertTrue(report['passed'], report)
        self.assertEqual(result['furniture'][0]['candidate_record_ids'], ['new'])
        self.assertNotIn('asset_id', request['furniture'][0])

    def test_recovery_cannot_override_an_original_pin(self):
        request, spec, _ = fixture()
        request['furniture'][0]['asset_id'] = 'old'
        state = self.state(request, spec)
        state['retained_records'] = {'sofa': {'asset_id': 'new', 'record_ids': ['new']}}
        with self.assertRaisesRegex(ValueError, 'recovery.*pin'):
            self.run_selection(request, spec, state)

    def test_changed_original_request_is_rejected(self):
        request, spec, _ = fixture()
        state = self.state(request, spec)
        request['entities'][0]['room_id'] = 'elsewhere'
        with self.assertRaisesRegex(ValueError, 'recovery.*fingerprint'):
            self.run_selection(request, spec, state)

    def test_retained_refs_narrow_only_temporary_bind_request(self):
        request, spec, catalog = fixture()
        request['furniture'][0].update(candidate_asset_ids=['old', 'new'],
                                       candidate_record_ids=['old', 'new'])
        before = copy.deepcopy(request)
        state = self.state(request, spec)
        state['retained_records'] = {'sofa': dict(asset_id='new', record_ids=['new'])}
        bound, retrieved = [], []
        def bind(rt, source):
            bound.append(copy.deepcopy(source))
            result = copy.deepcopy(source)
            refs = ['new'] if source['furniture'][0].get('candidate_record_ids') == ['new'] else []
            result['furniture'][0].update(candidate_record_ids=refs,
                                           candidate_asset_ids=['new'] if refs else [])
            return result, dict(entities=[dict(entity_id='sofa', candidate_record_ids=refs,
                                               record_rejections={})])
        def retrieve(index, needs, **kwargs):
            retrieved.append(copy.deepcopy(needs))
            return discovery(('new',), ('new',))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            _, result, report = prepare_dynamic_domains({'annotation_index': 'unused'}, request, spec,
                path, seed=1, recovery=state, retrieve=retrieve, bind=bind,
                load_catalog=lambda rt: catalog, qualify=lambda *args: None)
            saved = json.loads((path/'source_request.json').read_text())
        self.assertTrue(report['passed'], report)
        self.assertEqual(result['furniture'][0]['candidate_record_ids'], ['new'])
        self.assertEqual(bound[0]['furniture'][0]['candidate_record_ids'], ['new'])
        self.assertEqual(bound[0]['furniture'][0]['candidate_asset_ids'], ['old', 'new'])
        self.assertEqual(request, before)
        self.assertEqual(saved, before)
        self.assertEqual(report['request_fingerprint'], state['request_fingerprint'])
        self.assertEqual(report['needs'], retrieval_needs(before, spec))
        self.assertEqual(retrieved[0], [dict(n, exclude_asset_ids=[]) for n in report['needs']])

    def test_retained_collision_rejection_persists_round_evidence_without_bypass(self):
        request, spec, catalog = fixture()
        state = self.state(request, spec)
        state['retained_records'] = {'sofa': dict(asset_id='new', record_ids=['new'])}
        def bind(rt, source):
            result = copy.deepcopy(source)
            result['furniture'][0].update(candidate_record_ids=['new'], candidate_asset_ids=['new'])
            return result, dict(entities=[dict(entity_id='sofa', candidate_record_ids=['new'],
                                               record_rejections={})])
        collision = dict(status='completed', records={'new': dict(eligible=False,
            status='unknown', reason='unqualified_collision_representation',
            geometry_reason='open_boundary_edges')}, errors=[])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            _, result, report = prepare_dynamic_domains({'annotation_index': 'unused'}, request, spec,
                path, seed=1, recovery=state, retrieve=lambda *a, **kw: discovery(), bind=bind,
                load_catalog=lambda rt: catalog, qualify=lambda *args: None,
                collision_check=lambda *args: copy.deepcopy(collision))
            round_path = path/'dynamic_selection/round_01'
            for name in ('native_cache_binding.json', 'suitability.json', 'request.json',
                         'retained_selection_diagnostics.json'):
                self.assertTrue((round_path/name).is_file(), name)
            diagnostics = json.loads((round_path/'retained_selection_diagnostics.json').read_text())
        self.assertFalse(report['passed'])
        self.assertEqual(report['status'], 'retained_selection_no_longer_qualified')
        self.assertEqual(result['furniture'][0]['candidate_record_ids'], [])
        detail = diagnostics['entities']['sofa']
        self.assertEqual(detail['native_candidate_record_ids'], ['new'])
        self.assertEqual(detail['records']['new']['collision_qualification']['geometry_reason'],
                         'open_boundary_edges')

    def test_retained_native_binding_rejection_is_not_reinserted(self):
        request, spec, catalog = fixture()
        state = self.state(request, spec)
        state['retained_records'] = {'sofa': dict(asset_id='new', record_ids=['new'])}
        def bind(rt, source):
            result = copy.deepcopy(source)
            result['furniture'][0].update(candidate_record_ids=[], candidate_asset_ids=[])
            return result, dict(entities=[dict(entity_id='sofa', candidate_record_ids=[],
                record_rejections={'new': ['native_prepared_candidate_rejected']})])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            _, result, report = prepare_dynamic_domains({'annotation_index': 'unused'}, request, spec,
                path, seed=1, recovery=state, retrieve=lambda *a, **kw: discovery(), bind=bind,
                load_catalog=lambda rt: catalog, qualify=lambda *args: None)
            diagnostics = json.loads((path/'dynamic_selection/round_01/retained_selection_diagnostics.json').read_text())
        self.assertFalse(report['passed'])
        self.assertEqual(result['furniture'][0]['candidate_record_ids'], [])
        self.assertEqual(diagnostics['entities']['sofa']['records']['new']['native_binding_rejections'],
                         ['native_prepared_candidate_rejected'])

    def test_installation_rejection_advances_candidates_before_layout(self):
        request, spec, _ = fixture()
        def installation_bind(request, catalog):
            result = copy.deepcopy(request)
            rule = result['furniture'][0]
            rejected = [dict(entity_id='sofa', asset_id=a, reason='unsupported_mount')
                        for a in rule['candidate_asset_ids'] if a == 'old']
            if rejected:
                rule.update(candidate_asset_ids=[], candidate_record_ids=[])
            return result, dict(candidate_rejections=rejected, configuration_errors=[])
        _, result, report = self.run_selection(request, spec, None, installation_bind)
        self.assertTrue(report['passed'], report)
        self.assertEqual(result['furniture'][0]['candidate_asset_ids'], ['new'])
        self.assertEqual(len(report['rounds']), 2)

    def test_retained_child_waits_for_unprepared_replacement_parent(self):
        request, spec, _ = fixture()
        request.update(tasks=[], relations=[])
        request['entities'].append(dict(entity_id='child', category='lamp', role='lamp', room_id='living'))
        request['furniture'].append(dict(entity_id='child'))
        state = self.state(request, spec)
        state['excluded_by_need'] = {'sofa': ['old']}
        state['retained_records'] = {'child': dict(asset_id='lamp', record_ids=['lamp'])}
        catalog = {'lamp': dict(asset_id='lamp', dimensions_m=[.3, .3, .5])}
        def retrieve(*args, **kwargs):
            result = discovery(('new',), ('new',))
            result['needs'].append(dict(entity_id='child', ranked_assets=[dict(asset_id='lamp')], hits=[dict(asset_id='lamp')]))
            return result
        def bind(rt, original):
            result = copy.deepcopy(original)
            result['furniture'][0].update(candidate_record_ids=['new'] if 'new' in catalog else [], candidate_asset_ids=['new'] if 'new' in catalog else [])
            result['furniture'][1].update(candidate_record_ids=['lamp'], candidate_asset_ids=['lamp'])
            return result, {'passed': True}
        def installation_bind(result, catalog):
            pending = []
            if not result['furniture'][0]['candidate_record_ids']:
                result['furniture'][1].update(candidate_record_ids=[], candidate_asset_ids=[])
                pending = ['child']
            return result, dict(configuration_errors=[], candidate_rejections=[], pending_entity_ids=pending)
        def activate(rt, rows, out):
            catalog['new'] = dict(asset_id='new', dimensions_m=[2.7, .9, .9])
            return dict(status='ok', assets=[dict(asset_id='new', status='activated')])
        with tempfile.TemporaryDirectory() as directory:
            _, result, report = prepare_dynamic_domains({'annotation_index':'unused'}, request, spec,
                Path(directory), seed=1, recovery=state, retrieve=retrieve, bind=bind,
                load_catalog=lambda rt:catalog, qualify=lambda *args:None,
                activate=activate, installation_bind=installation_bind)
        self.assertTrue(report['passed'], report)
        self.assertEqual(result['furniture'][1]['candidate_asset_ids'], ['lamp'])

    def test_cache_failure_takes_priority_over_missing_replacement(self):
        request, spec, catalog = fixture()
        request.update(tasks=[], relations=[])
        request['entities'][0]['requirements'] = {'best_effort_furnishing': True}
        request['entities'].append(dict(entity_id='kept', category='sofa', role='sofa',
                                        room_id='living'))
        request['furniture'].append(dict(entity_id='kept'))
        state = self.state(request, spec, required_entity_ids=['sofa', 'kept'])
        def bind(runtime, original):
            result = copy.deepcopy(original)
            result['furniture'][0].update(candidate_record_ids=[], candidate_asset_ids=[])
            result['furniture'][1].update(candidate_record_ids=['new'], candidate_asset_ids=['new'])
            return result, {'passed': True}
        def retrieve(*args, **kwargs):
            result = discovery((), ())
            kept = discovery()['needs'][0]
            kept['entity_id'] = 'kept'
            result['needs'].append(kept)
            return result
        for errors in (['cache infrastructure unavailable'], []):
            with self.subTest(errors=errors), tempfile.TemporaryDirectory() as directory:
                _, result, report = prepare_dynamic_domains({'annotation_index': 'unused'}, request, spec,
                    Path(directory), seed=1, recovery=state, retrieve=retrieve, bind=bind,
                    load_catalog=lambda rt: catalog, qualify=lambda *args: None,
                    layout_cache_check=lambda *args: ({}, dict(passed=False, errors=errors)))
                self.assertFalse(report['passed'])
                self.assertEqual(report['status'], 'native_layout_cache_failed')
                self.assertEqual(report['errors'], errors)
                self.assertEqual(report['layout_unresolved_entities'], ['sofa'])
                self.assertEqual(len(result['entities']), 2)

    def test_known_floor_lamp_skipped_before_preparation_for_surface_lamp(self):
        request, spec, _ = fixture()
        request.update(tasks=[], relations=[])
        request['entities'][0].update(category='lamp', role='lamp', procedural_kind='bedside_lamp')
        catalog = {'table': dict(asset_id='table', dimensions_m=[.3,.3,.5], category='table_lamp')}
        def retrieve(*args, **kwargs):
            result = discovery(('floor', 'ceiling', 'wall', 'table'), ('floor', 'ceiling', 'wall', 'table'))
            for row in result['needs'][0]['ranked_assets']:
                row.update(source_admission_projection='native_annotation_entry_v1',
                    source_admission_metadata=dict(category={'ceiling':'ceiling_light'}.get(row['asset_id'],row['asset_id']+'_lamp')))
            return result
        def bind(runtime, original):
            result = copy.deepcopy(original)
            result['furniture'][0].update(candidate_record_ids=['table'],candidate_asset_ids=['table'])
            return result, {'passed': True}
        def activate(*args):
            self.fail('Known incompatible floor lamp must not reach native preparation')
        with tempfile.TemporaryDirectory() as directory:
            _, result, report = prepare_dynamic_domains({'annotation_index':'unused'},request,spec,
                Path(directory),seed=1,retrieve=retrieve,bind=bind,load_catalog=lambda rt:catalog,
                qualify=lambda *args:None,activate=activate)
        self.assertTrue(report['passed'], report)
        self.assertEqual(result['furniture'][0]['candidate_asset_ids'], ['table'])
        self.assertEqual(len(report['rounds']), 1)
        self.assertTrue({'floor','ceiling','wall'} <= set(report['excluded_by_need']['sofa']))


if __name__ == '__main__':
    unittest.main()
