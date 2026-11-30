"""Task 017: relax kitchens before changing assets; prefer viable replacements."""
import copy
from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import layout_recovery as recovery
import test_compact_kitchen_014 as prior
import test_dynamic_selection as selection_tests
from test_layout_recovery import fixture


def compact(level=3, room='kitchen'):
    return dict(level=level, room_ids=[room])


def empty_domain_report(report):
    report['rooms'][1]['conflict_evidence'] = [
        dict(entity_ids=['hood'], reason='furniture_collision', count=99),
        dict(entity_id='counter', entity_ids=['counter'], reason='no_native_pose_domain', count=1)]


class CompactKitchenEarly017Tests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        for name in ('RHG_COMPACT_KITCHEN', 'RHG_LAYOUT_RECOVERY_POLICY',
                     'RHG_EARLY_OMISSION_MIN_ATTEMPTS', 'RHG_LAYOUT_CONTEXT_MAX_ATTEMPTS'):
            os.environ.pop(name, None)

    def test_disabled_plan_matches_pre017_serialized_plan(self):
        original, selected, domains, report = fixture()
        empty_domain_report(report)
        expected = dict(infeasibility_proven=False, inventory_reduction_allowed=False,
            candidate_exclusions_scope='this_case_and_current_layout_search_branch',
            conflict_priority_basis='search_wide_conflict_counts',
            conflict_counts=dict(hood=99, counter=1), conflict_scope='failed_room',
            status='retry_same_style_function_pool', failed_room_id='kitchen',
            changed_entity_id='hood', excluded_by_need={'hood': ['hood_a']},
            retained_records=dict(counter=dict(asset_id='counter_a', record_ids=['counter_a_ref']),
                                  sofa=dict(asset_id='sofa_a', record_ids=['sofa_a_ref'])),
            fixed_entities=[dict(entity_id='sofa', room_id='living', asset_id='sofa_a',
                dimensions_m=[2, 1, 1], center_xy_m=[2, 2], yaw_deg=0, base_z_m=0,
                record_id='sofa_a_ref')], required_entity_ids=['counter', 'hood', 'sofa'],
            native_failure_status='search_budget_exhausted')
        for flag in (None, '0', 'true'):
            with self.subTest(flag=flag):
                if flag is not None:
                    os.environ['RHG_COMPACT_KITCHEN'] = flag
                # The disabled path must not inspect even an invalid compact config.
                selected['search'] = {'compact_kitchen': 'unused'}
                actual = recovery.plan_recovery(original, selected, report, domains, {})
                self.assertEqual(json.dumps(actual).encode(), json.dumps(expected).encode())

    def test_kitchen_relaxes_before_available_replacements_and_omissions(self):
        os.environ['RHG_COMPACT_KITCHEN'] = '1'
        for status in sorted(recovery.LAYOUT_FAILURES):
            for level in (0, 1, 2):
                with self.subTest(status=status, level=level):
                    original, selected, domains, report = fixture()
                    report['status'] = status
                    if level:
                        selected['search'] = {'compact_kitchen': compact(level)}
                    for request in (original, selected):
                        request['entities'][1]['requirements'] = {'best_effort_furnishing': True}
                    before = copy.deepcopy(selected)
                    excluded = {'counter': ['counter_a', 'source_bad'], 'sofa': ['sofa_bad']}
                    plan = recovery.plan_recovery(original, selected, report, domains, excluded,
                        history_counts={'kitchen': {'counter': 4}})
                    self.assertEqual(plan['status'], 'retry_with_compact_kitchen')
                    self.assertEqual(plan['compact_kitchen'], compact(level + 1))
                    self.assertEqual(plan['compact_kitchen_level'], level + 1)
                    self.assertEqual(plan['failed_room_id'], 'kitchen')
                    self.assertEqual(plan['native_failure_status'], status)
                    self.assertEqual(plan['excluded_by_need'],
                                     {'counter': ['source_bad'], 'sofa': ['sofa_bad']})
                    self.assertNotIn('changed_entity_id', plan)
                    self.assertEqual(selected, before)
                    self.assertEqual(excluded['counter'], ['counter_a', 'source_bad'])

    def test_level_three_resumes_replacements_then_exhaustion(self):
        os.environ['RHG_COMPACT_KITCHEN'] = '1'
        original, selected, domains, report = fixture()
        selected['search'] = {'compact_kitchen': compact()}
        self.assertEqual(recovery.plan_recovery(original, selected, report, domains, {})['status'],
                         'retry_same_style_function_pool')
        excluded = {eid: list(assets) for eid, assets in domains.items()}
        self.assertEqual(recovery.plan_recovery(original, selected, report, domains, excluded)['status'],
                         'layout_candidates_exhausted')

    def test_other_failure_types_keep_their_plan(self):
        original, selected, domains, report = fixture()
        selected['search'] = {'compact_kitchen': 'unused'}
        for status, passed in [('renderer_missing', False), ('search_budget_exhausted', True)]:
            report.update(status=status, passed=passed)
            expected = recovery.plan_recovery(original, selected, report, domains, {})
            with patch.dict(os.environ, {'RHG_COMPACT_KITCHEN': '1'}):
                self.assertEqual(recovery.plan_recovery(original, selected, report, domains, {}), expected)

    def test_non_kitchen_plan_unchanged(self):
        original, selected, domains, report = fixture()
        for request in (original, selected):
            for entity in request['entities']:
                if entity['room_id'] == 'kitchen':
                    entity['room_id'] = 'bath'
        report['rooms'][1]['room_id'] = 'bath'
        empty_domain_report(report)
        selected['search'] = {'compact_kitchen': compact()}
        expected = recovery.plan_recovery(original, selected, report, domains, {})
        with patch.dict(os.environ, {'RHG_COMPACT_KITCHEN': '1'}):
            self.assertEqual(recovery.plan_recovery(original, selected, report, domains, {}), expected)

    def test_custom_kitchen_detection_reuses_all_existing_sources(self):
        os.environ['RHG_COMPACT_KITCHEN'] = '1'
        for source in ('original', 'selected', 'report', 'room_types'):
            with self.subTest(source=source):
                original, selected, domains, report = fixture()
                for request in (original, selected):
                    for entity in request['entities']:
                        if entity['room_id'] == 'kitchen':
                            entity['room_id'] = 'galley'
                report['rooms'][1]['room_id'] = 'galley'
                kwargs = {}
                if source in ('original', 'selected'):
                    request = original if source == 'original' else selected
                    request['floor_plan'] = {'rooms': [dict(room_id='galley', room_type='kitchen')]}
                elif source == 'report':
                    report['rooms'][1]['room_type'] = 'kitchen'
                else:
                    kwargs['compact_room_types'] = {'galley': 'kitchen'}
                plan = recovery.plan_recovery(original, selected, report, domains, {}, **kwargs)
                self.assertEqual(plan['compact_kitchen'], compact(1, 'galley'))

    def test_native_attempt_level_is_used_for_early_upgrade(self):
        os.environ['RHG_COMPACT_KITCHEN'] = '1'
        original, selected, domains, report = fixture()
        native = copy.deepcopy(selected)
        native['search'] = {'compact_kitchen': compact(2)}
        plan = recovery.plan_recovery(original, selected, report, domains, {}, compact_selected=native)
        self.assertEqual(plan['compact_kitchen'], compact(3))

    def test_empty_domains_precede_higher_conflict_counts_under_every_policy(self):
        os.environ['RHG_COMPACT_KITCHEN'] = '1'
        original, selected, domains, report = fixture()
        selected['search'] = {'compact_kitchen': compact()}
        empty_domain_report(report)
        for policy in ('conflict_weighted', 'functional_fair_v1', 'functional_context_v2',
                       'functional_context_v3', 'stable_group_v1'):
            with self.subTest(policy=policy):
                plan = recovery.plan_recovery(original, selected, report, domains, {}, policy=policy)
                self.assertEqual(plan['changed_entity_id'], 'counter')
                self.assertEqual(plan.get('empty_domain_priority'), ['counter'])
                self.assertEqual(plan['conflict_counts'], {'hood': 99, 'counter': 1})

    def test_empty_domain_promotion_uses_entity_ids_and_preserves_pins(self):
        os.environ['RHG_COMPACT_KITCHEN'] = '1'
        original, selected, domains, report = fixture()
        selected['search'] = {'compact_kitchen': compact()}
        empty_domain_report(report)
        report['rooms'][1]['conflict_evidence'][1].pop('entity_id')
        plan = recovery.plan_recovery(original, selected, report, domains, {})
        self.assertEqual(plan['changed_entity_id'], 'counter')
        original['furniture'][0]['asset_id'] = 'counter_a'
        plan = recovery.plan_recovery(original, selected, report, domains, {})
        self.assertEqual(plan['changed_entity_id'], 'hood')
        self.assertEqual(plan['empty_domain_priority'], ['counter'])

    def test_empty_domain_actor_precedes_its_nonempty_support_parent(self):
        os.environ['RHG_COMPACT_KITCHEN'] = '1'
        original, selected, domains, report = fixture()
        selected['search'] = {'compact_kitchen': compact()}
        empty_domain_report(report)
        report['rooms'][1]['conflict_evidence'][1]['entity_ids'] = ['counter', 'hood']
        plan = recovery.plan_recovery(original, selected, report, domains, {})
        self.assertEqual(plan['changed_entity_id'], 'counter')
        self.assertEqual(plan['empty_domain_priority'], ['counter'])

    def test_stove_replacement_plan_records_cooktop_order(self):
        os.environ['RHG_COMPACT_KITCHEN'] = '1'
        original, selected, domains, report = fixture()
        for request in (original, selected):
            request['entities'][0].update(role='stove', category='stove')
        native = copy.deepcopy(selected)
        native['search'] = {'compact_kitchen': compact()}
        plan = recovery.plan_recovery(original, selected, report, domains, {}, compact_selected=native)
        self.assertEqual(plan['changed_entity_id'], 'counter')
        self.assertIs(plan.get('stove_cooktop_first'), True)
        os.environ.pop('RHG_COMPACT_KITCHEN')
        self.assertNotIn('stove_cooktop_first', recovery.plan_recovery(
            original, selected, report, domains, {}, compact_selected=native))

    def test_level_three_native_config_is_preserved_during_omission_replay(self):
        from layout_recovery_evidence import proven_omission
        import test_layout_recovery
        os.environ['RHG_COMPACT_KITCHEN'] = '1'
        original, selected, domains, report = test_layout_recovery.LayoutRecoveryTests().budget_case()
        native = copy.deepcopy(selected)
        native['search'] = {'compact_kitchen': compact()}
        report['effective_policies'] = {'search': copy.deepcopy(native['search'])}
        counts = {'kitchen': {'counter': 3}}
        plan = recovery.plan_recovery(original, selected, report, domains, {},
                                      history_counts=counts, compact_selected=native)
        self.assertEqual(plan['status'], 'retry_with_recorded_layout_gap')
        context = dict(original=original, selected=selected, report=report, excluded={},
            pool={'report': {'needs': [dict(entity_id=eid,
                ranked_assets=[dict(asset_id=aid) for aid in assets]) for eid, assets in domains.items()]}})
        for saved_level in (None, 1):
            with self.subTest(saved_level=saved_level):
                if saved_level is not None:
                    selected['search'] = {'compact_kitchen': compact(saved_level)}
                before = copy.deepcopy(selected)
                replay = proven_omission(Path('/unused'), context, {}, history_counts=counts)
                self.assertEqual(replay, plan)
                self.assertEqual(selected, before)

    def test_exhausted_tail_keeps_reported_level_three(self):
        os.environ['RHG_COMPACT_KITCHEN'] = '1'
        original, selected, domains, report = fixture()
        report['effective_policies'] = {'search': {'compact_kitchen': compact()}}
        excluded = {eid: list(assets) for eid, assets in domains.items()}
        plan = recovery.plan_recovery(original, selected, report, domains, excluded)
        self.assertEqual(plan['status'], 'layout_candidates_exhausted')

    def test_replacement_request_keeps_compact_through_native_conversion(self):
        os.environ['RHG_COMPACT_KITCHEN'] = '1'
        from task_scene_setup import native_request
        helper = prior.CompactKitchenController014Tests()
        for native_only in (False, True):
            with self.subTest(native_only=native_only), tempfile.TemporaryDirectory() as directory, \
                    helper.patches(), ExitStack() as stack:
                root = Path(directory)
                selected, report = helper.write_case(root)
                selection = recovery.read(root/'dynamic_selection.json')
                selection['excluded_by_need'] = {}
                recovery.save(root/'dynamic_selection.json', selection)
                selected['task_text'] = 'Small kitchen'
                for entity in selected['entities']:
                    entity['role'] = entity['category'] = entity['entity_id']
                selected['search']['compact_kitchen'] = compact()
                saved = copy.deepcopy(selected)
                if native_only:
                    saved['search'].pop('compact_kitchen')
                recovery.save(root/'request.json', saved)
                attempt = root/'native_attempt'
                recovery.save(attempt/'request.json', selected)
                runtime = recovery.read(root/'runtime.json')
                runtime['retrieval_index'] = 'unused_index'
                recovery.save(root/'runtime.json', runtime)
                rebuilt = copy.deepcopy(saved)
                rebuilt['search'].pop('compact_kitchen', None)
                selection = recovery.read(root/'dynamic_selection.json')
                stack.enter_context(patch('dynamic_selection.prepare_dynamic_domains',
                                         return_value=(runtime, rebuilt, selection)))
                stack.enter_context(patch('furnishing_fulfillment.effective_scene_spec',
                                         side_effect=lambda spec, *args: spec))
                stack.enter_context(patch('task_asset_selection.prepared_catalog', return_value=({}, None)))
                stack.enter_context(patch('style_candidate_pools.CandidatePoolSession.restore'))
                stack.enter_context(patch('selection_pipeline.optimize_selection',
                    side_effect=lambda request, *args, **kwargs: (request, {'retrieval': {'errors': []}})))
                choice = recovery.prepare_recovery_choice(root, root, dict(report=report, attempt=str(attempt)),
                    prior.ENGINE, attempt_number=2, retry_preparer=recovery._prepare_retry)
                self.assertEqual(choice['plan']['status'], 'retry_same_style_function_pool')
                request = recovery.read(Path(choice['case'])/'request.json')
                self.assertEqual(request['search']['compact_kitchen'], compact())
                self.assertEqual(native_request(request)['search']['compact_kitchen'], compact())


class CooktopCandidateOrder017Tests(unittest.TestCase):
    def run_selection(self, *, enabled=True, dimensions=True, excluded=(), blocked=False, level=3):
        from furnishing_fulfillment import fingerprint
        request, spec, _ = selection_tests.fixture()
        request['entities'][0].update(role='stove', category='stove', room_id='kitchen')
        spec['rooms'][0]['room_id'] = 'kitchen'
        request['search'] = {'compact_kitchen': compact(level)}
        catalog = dict(floor=dict(asset_id='floor', dimensions_m=[.6, .6, .89]),
                       cooktop=dict(asset_id='cooktop', dimensions_m=[.6, .55, .30]))
        state = dict(status='retry_same_style_function_pool', changed_entity_id='sofa',
                     request_fingerprint=fingerprint([request, spec]), stove_cooktop_first=True,
                     excluded_by_need={'sofa': list(excluded)})
        def retrieve(*args, **kwargs):
            discovery = selection_tests.discovery(('floor', 'cooktop'), ('floor', 'cooktop'))
            if dimensions:
                for hit in discovery['needs'][0]['ranked_assets']:
                    hit['dimensions_m'] = catalog[hit['asset_id']]['dimensions_m']
            return discovery
        with patch.dict(os.environ, {'RHG_COMPACT_KITCHEN': '1' if enabled else '0'}), \
                redirect_stdout(io.StringIO()), ExitStack() as stack:
            if blocked:
                import support_selection_progress as support
                real_assignment = support.ranked_assignment
                # Force this stove into the constrained-endpoint ordering path.
                def assign(*args, **kwargs):
                    args = list(args)
                    args[6] = {('sofa', 'absent_parent', 'sofa', 'absent_child')}
                    return real_assignment(*args, **kwargs)
                stack.enter_context(patch.object(support, 'ranked_assignment', side_effect=assign))
            (_, result, audit), _ = selection_tests.DynamicSelectionTests().run_case(
                request, spec, catalog, retrieve=retrieve, recovery=state)
        self.assertTrue(audit['passed'], audit)
        return result['furniture'][0]['candidate_asset_ids']

    def test_cooktop_at_height_threshold_is_selected_before_floor_range(self):
        for level in (1, 2, 3):
            with self.subTest(level=level):
                self.assertEqual(self.run_selection(level=level), ['cooktop'])

    def test_cooktop_order_also_precedes_support_pair_assignment(self):
        self.assertEqual(self.run_selection(blocked=True), ['cooktop'])

    def test_floor_range_remains_available_after_cooktops_are_exhausted(self):
        self.assertEqual(self.run_selection(excluded=['cooktop']), ['floor'])

    def test_missing_dimensions_and_disabled_feature_keep_original_order(self):
        self.assertEqual(self.run_selection(dimensions=False), ['floor'])
        self.assertEqual(self.run_selection(enabled=False), ['floor'])

    def test_unknown_dimensions_keep_their_positions_and_known_order_is_stable(self):
        import dynamic_selection
        rows = [dict(asset_id='floor1', dimensions_m=[.6, .6, .9]), dict(asset_id='unknown'),
                dict(asset_id='cooktop1', dimensions_m=[.6, .6, .1]),
                dict(asset_id='bad', dimensions_m=[.6, .6, float('nan')]),
                dict(asset_id='floor2', dimensions_m=[.6, .6, .8]),
                dict(asset_id='cooktop2', dimensions_m=[.6, .6, .3])]
        ordered = dynamic_selection._cooktop_first(rows)
        self.assertEqual([r['asset_id'] for r in ordered],
                         ['cooktop1', 'unknown', 'cooktop2', 'bad', 'floor1', 'floor2'])
        self.assertEqual([r['asset_id'] for r in rows],
                         ['floor1', 'unknown', 'cooktop1', 'bad', 'floor2', 'cooktop2'])


if __name__ == '__main__':
    unittest.main()
