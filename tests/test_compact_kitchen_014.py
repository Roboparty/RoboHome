"""Task 014: opt-in, room-scoped compact kitchen recovery."""
import copy
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import layout_recovery as recovery
import recovery_search_budget as budget

ENGINE = (Path(__file__).resolve().parents[1] / 'src') / 'engine'
for path in (ENGINE, ENGINE / 'source', ENGINE / 'source/scripts/internal/scene_generation/real_assets'):
    sys.path.insert(0, str(path))
import joint_layout as joint
import functional_layout as functional
from test_layout_recovery import fixture, clean_failure_receipts


class CompactKitchenPlumbingTests(unittest.TestCase):
    def test_native_request_keeps_compact_kitchen(self):
        from task_scene_setup import native_request
        config = {'level': 2, 'room_ids': ['kitchen']}
        request = {'task_text': 'test', 'entities': [], 'search': {'compact_kitchen': config}}
        before = copy.deepcopy(request)
        with patch.dict(os.environ, {}, clear=True):
            result = native_request(request)
        self.assertEqual(result['search']['compact_kitchen'], config)
        self.assertEqual(request, before)

    def test_budget_receipt_and_retry_preserve_compact_kitchen(self):
        config = {'level': 1, 'room_ids': ['kitchen']}
        request = {'search': {'max_seconds_total': 1800,
                             'compact_kitchen': config,
                             'room_budget_overrides': {'kitchen': {'max_nodes_per_room': 20}}}}
        runtime = {'layout_recovery_budget': {'search_policy': budget.POLICY}}
        with patch.dict(os.environ, {}, clear=True):
            receipt = budget.configure(request, runtime)
        for key in ('input_search', 'effective_search'):
            self.assertEqual(receipt[key]['compact_kitchen'], config)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            retry = root / 'retry'
            retry.mkdir()
            for case in (root, retry):
                for name, value in (('source_request.json', request),
                                    ('request.json', request), ('runtime.json', runtime)):
                    recovery.save(case / name, value)
            recovery.save(root / 'recovery_search_budget.json', receipt)
            # An upgrade changes only the selected request, not the root budget proof.
            upgraded = copy.deepcopy(request)
            upgraded['search']['compact_kitchen']['level'] = 2
            recovery.save(retry / 'request.json', upgraded)
            selected_before = (retry / 'request.json').read_bytes()
            budget.copy_to_retry(root, retry)
            self.assertEqual(budget.validate(retry), receipt)
            self.assertEqual((retry / 'request.json').read_bytes(), selected_before)
            self.assertEqual(recovery.read(retry / 'request.json'), upgraded)

    def test_dynamic_selection_preserves_compact_kitchen(self):
        from test_dynamic_selection import fixture
        from test_dynamic_selection_recovery import SelectionRecoveryTests
        request, spec, _ = fixture()
        request['search'] = {'max_seconds_total': 540,
                             'compact_kitchen': {'level': 3, 'room_ids': ['kitchen']}}
        before = copy.deepcopy(request['search'])
        helper = SelectionRecoveryTests()
        state = helper.state(request, spec)
        state['excluded_by_need'] = {'sofa': ['old', 'new']}
        with patch.dict(os.environ, {}, clear=True):
            _, result, report = helper.run_selection(request, spec, state)
        self.assertTrue(report['passed'], report)
        self.assertEqual(result['search'], before)
        self.assertEqual(request['search'], before)


def compact(level=1, rooms=('kitchen',)):
    return dict(level=level, room_ids=list(rooms))


def with_compact(function, *args, config=None):
    return function(*args, compact_kitchen=config)


def item(role='refrigerator', **extra):
    pose = dict(entity_id=role, room_id='kitchen', role=role,
        center_xy_m=[1., .5], dimensions_m=[.6, .6, 1.8], yaw_deg=0.,
        base_z_m=0., wall_anchor='S', _inner=[0., 0., 5., 5.],
        layout_relation='front_clearance_m=0.80')
    pose.update(extra)
    return pose


def plan(orientation='H', actual=None):
    window = dict(window_id='w', room_id='kitchen', wall_orientation=orientation,
        window_interval_m=[1., 4.], wall_line_m=0., side='S' if orientation == 'H' else 'W',
        sill_height_m=.9, head_height_m=2.4)
    result = dict(wall_height_m=3., doors=[], windows=[window])
    if actual:
        result['_window_geometry'] = {'w': dict(visible_interval_m=actual,
            visible_vertical_interval_m=[.9, 2.4])}
    return result


class CompactSolverTests(unittest.TestCase):
    def test_access_caps_each_kitchen_role_and_facing(self):
        for role, cap in [('kitchen_counter', .6), ('refrigerator', .6), ('oven', .5), ('cooktop', .5), ('stove', .5)]:
            for side, axis in [('W', 0), ('E', 0), ('S', 1), ('N', 1)]:
                with self.subTest(role=role, side=side):
                    access = with_compact(joint.pose_access_box, item(role), side, config=compact())
                    self.assertAlmostEqual(access[axis+2]-access[axis], cap)

    def test_semantic_counter_alias_is_capped(self):
        pose = item('cabinet', binding_semantic_key='kitchen_counter')
        access = with_compact(joint.pose_access_box, pose, 'S', config=compact())
        self.assertAlmostEqual(access[3]-access[1], .6)

    def test_existing_smaller_access_and_non_kitchen_roles_unchanged(self):
        for role in ['kitchen_counter', 'refrigerator', 'oven', 'desk']:
            pose = item(role, layout_relation='front_clearance_m=0.30')
            self.assertEqual(with_compact(joint.pose_access_box, pose, 'S', config=compact()), joint.pose_access_box(pose, 'S'))
        self.assertEqual(with_compact(joint.pose_access_box, item('desk'), 'S', config=compact()), joint.pose_access_box(item('desk'), 'S'))
        self.assertIsNone(with_compact(joint.pose_access_box, item(layout_relation=''), 'S', config=compact()))

    def test_absent_zero_or_other_room_preserves_access(self):
        pose = item()
        baseline = joint.pose_access_box(pose, 'S')
        for config in [None, compact(0), compact(3, ('other',)), compact(3, ())]:
            self.assertEqual(with_compact(joint.pose_access_box, pose, 'S', config=config), baseline)

    def gap_errors(self, gap, level=2, room='kitchen', reverse=False):
        stove = item('oven', dimensions_m=[.6, .6, .8], room_id=room)
        fridge = item(center_xy_m=[1.6+gap, .5], room_id=room)
        pose, other = (fridge, stove) if reverse else (stove, fridge)
        return with_compact(functional.stove_fridge_errors, pose, {other['entity_id']: other}, joint.bounds, config=compact(level))

    def test_level_two_gap_threshold_both_placement_orders(self):
        for reverse in [False, True]:
            self.assertEqual(self.gap_errors(.075, reverse=reverse), [])
            self.assertEqual(self.gap_errors(.05, reverse=reverse), [])
            self.assertTrue(self.gap_errors(.049, reverse=reverse))
            self.assertTrue(self.gap_errors(.075, level=1, reverse=reverse))
            self.assertTrue(self.gap_errors(.075, room='other', reverse=reverse))

    def window_errors(self, pose, level=3, shell=None):
        return [error for error in with_compact(joint.placement_errors, pose, {}, shell or plan(), [], config=compact(level))
                if error['reason']=='retained_window']

    def test_fridge_window_overlap_at_one_third_allowed(self):
        pose = item(center_xy_m=[1.5, .5], dimensions_m=[1., .6, 1.8])
        self.assertEqual(self.window_errors(pose), [])
        self.assertTrue(self.window_errors(pose, level=2))
        self.assertTrue(self.window_errors(dict(pose, dimensions_m=[1.01, .6, 1.8])))

    def test_visible_window_width_and_vertical_wall_axis(self):
        pose = item(center_xy_m=[1.2, .5])  # .5m overlap; visible width is only .9m.
        self.assertTrue(self.window_errors(pose, shell=plan(actual=[1., 1.9])))
        pose = item(center_xy_m=[.5, 1.2], wall_anchor='W')
        self.assertEqual(self.window_errors(pose, shell=plan('V')), [])
        self.assertTrue(self.window_errors(pose, shell=plan('V', actual=[1., 1.9])))

    def test_window_relaxation_is_fridge_and_room_only(self):
        for role in ['kitchen_counter', 'oven', 'bed']:
            self.assertTrue(self.window_errors(item(role, center_xy_m=[1.2, .5])))
        pose = item(center_xy_m=[1.2, .5], room_id='other')
        shell = plan(); shell['windows'][0]['room_id'] = 'other'
        self.assertTrue(self.window_errors(pose, shell=shell))

    def test_hard_collision_wall_and_door_errors_are_not_removed(self):
        pose = item(center_xy_m=[1.2, .5])
        other = item('oven', center_xy_m=list(pose['center_xy_m']))
        errors = with_compact(joint.placement_errors, pose, {'oven': other}, plan(), [], config=compact(3))
        self.assertIn('furniture_collision', [e['reason'] for e in errors])
        pose['_inner'] = [1.3, 0., 5., 5.]
        self.assertIn('native_furniture_outside_room', [e['reason'] for e in with_compact(joint.placement_errors, pose, {}, plan(), [], config=compact(3))])

    def test_zero_level_preserves_entire_pose_domain_and_errors(self):
        pose = item(); pose.pop('_inner')
        candidate = dict(asset_id='fridge', dimensions_m=pose['dimensions_m'], canonical_front_axis='+Y')
        room = dict(room_id='kitchen', bounds_m=[0., 0., 4., 4.])
        shell = dict(wall_height_m=3., rooms=[room], windows=[], doors=[])
        request = dict(search=dict(grid_step_m=.4, critical_boundary_poses=True), support_region_policy='legacy_vertex', floor_cover_policy='legacy')
        baseline = joint.positions(pose, candidate, room, shell, {}, request)
        request['search']['compact_kitchen'] = compact(0)
        self.assertEqual(joint.positions(pose, candidate, room, shell, {}, request), baseline)
        fridge = item(center_xy_m=[1.675, .5])
        stove = item('oven')
        expected = joint.placement_errors(fridge, {'oven': stove}, plan(), [])
        self.assertEqual(with_compact(joint.placement_errors, fridge, {'oven': stove}, plan(), [], config=compact(0)), expected)

    def test_supported_cooktop_and_free_range_use_same_cap(self):
        cooktop = item('oven', supported_by_entity_id='counter', dimensions_m=[.6, .6, .1])
        floor = functional.floor_range_entity(cooktop, dict(dimensions_m=[.6, .6, .9]))
        for pose in [cooktop, floor]:
            access = with_compact(joint.pose_access_box, pose, 'S', config=compact())
            self.assertAlmostEqual(access[3]-access[1], .5)

    def test_solve_applies_level_and_retains_config_in_report(self):
        pose = item(center_xy_m=[1.2, .5], asset_id='fridge')
        shell = plan(); shell['rooms'] = [dict(room_id='kitchen', bounds_m=[0., 0., 5., 5.])]
        manifest = dict(entities=[pose], floor_plan=shell)
        candidate = dict(asset_id='fridge', dimensions_m=pose['dimensions_m'], category='refrigerator', canonical_front_axis='+Y', asset_sha256='a'*64, runtime_sha256='b'*64)
        for level in [0, 2, 3]:
            config = compact(level)
            request = dict(mode='pool', _sha256='a'*64, task_text='Compact kitchen',
                furniture=[dict(entity_id='refrigerator', candidate_asset_ids=['fridge'])],
                search=dict(compact_kitchen=config, max_nodes_per_room=100, max_seconds_per_room=5),
                support_region_policy='legacy_vertex', floor_cover_policy='legacy')
            # No measured shell or entrance: the real passage check is disabled for this fixture.
            passage = Mock()
            passage.structure_error.return_value = None
            passage.errors.return_value = []
            passage.report.return_value = dict(enabled=False)
            passage_module = SimpleNamespace(RequiredPassage=Mock(return_value=passage))
            with tempfile.TemporaryDirectory() as folder, \
                    patch.dict(sys.modules, {'required_passage': passage_module}), \
                    patch('bind_fixed_layout.prepared_candidate', return_value=True), \
                    patch('bind_fixed_layout.semantic_match', return_value=True), \
                    patch.object(joint, 'candidate_suitability', return_value=None), \
                    patch.object(joint, 'dimension_reason', return_value=None), \
                    patch.object(joint, 'requires_qualified_front', return_value=False), \
                    patch.object(joint, 'positions', return_value=[dict(pose)]):
                if level == 3:
                    chosen, report = joint.solve(manifest, [candidate], request, folder)
                    self.assertTrue(report['passed'])
                    self.assertEqual(set(chosen), {'refrigerator'})
                else:
                    with self.assertRaises(joint.JointLayoutFailure):
                        joint.solve(manifest, [candidate], request, folder)
                report = json.loads((Path(folder)/'joint_search_report.json').read_text())
                self.assertEqual(report['effective_policies']['search']['compact_kitchen'], config)
                if level < 3:
                    self.assertEqual(report['rooms'][0]['rejections'], {'retained_window': 1})

    def test_positions_use_room_scoped_access_depth(self):
        pose = item(); pose.pop('_inner')
        candidate = dict(asset_id='fridge', dimensions_m=pose['dimensions_m'], canonical_front_axis='+Y')
        room = dict(room_id='kitchen', bounds_m=[0., 0., 4., 4.])
        shell = dict(wall_height_m=3., rooms=[room], windows=[], doors=[])
        request = dict(search=dict(grid_step_m=.4, compact_kitchen=compact()), support_region_policy='legacy_vertex', floor_cover_policy='legacy')
        before = copy.deepcopy(request)
        poses = joint.positions(pose, candidate, room, shell, {}, request)
        self.assertTrue(poses)
        for p in poses:
            access = p['_access']; front = joint.front_vector(p); axis = 0 if abs(front[0])>abs(front[1]) else 1
            self.assertAlmostEqual(access[axis+2]-access[axis], .6)
        self.assertEqual(request, before)

    def test_measured_support_recheck_keeps_compact_rules(self):
        pose = item(center_xy_m=[1.2, .5])
        resolved, errors = with_compact(joint.measured_support_updates, {pose['entity_id']: pose}, {}, plan(), [], config=compact(3))
        self.assertEqual(errors, [])
        self.assertIsNotNone(resolved)


class CompactKitchenController014Tests(unittest.TestCase):
    def case_data(self):
        original, selected, domains, report = fixture()
        original['search'] = dict(max_seconds_total=120)
        selected['search'] = dict(original['search'])
        excluded = {eid: list(assets) + ['unrelated_exclusion'] for eid, assets in domains.items()}
        return original, selected, domains, report, excluded

    def test_first_kitchen_failure_advances_through_three_levels(self):
        original, selected, domains, report, excluded = self.case_data()
        with patch.dict(os.environ, {'RHG_COMPACT_KITCHEN': '1'}):
            for current in range(3):
                selected['search']['compact_kitchen'] = dict(level=current, room_ids=['old_kitchen'])
                plan = recovery.plan_recovery(original, selected, report, domains, excluded)
                self.assertEqual(plan['status'], 'retry_with_compact_kitchen')
                self.assertEqual(plan['compact_kitchen_level'], current + 1)
                self.assertEqual(plan['compact_kitchen'], dict(level=current+1, room_ids=['old_kitchen', 'kitchen']))
                self.assertEqual(plan['room_ids'], ['kitchen'])
                self.assertEqual(plan['excluded_by_need']['counter'], ['counter_b', 'unrelated_exclusion'])
                self.assertEqual(plan['excluded_by_need']['sofa'], excluded['sofa'])
            selected['search']['compact_kitchen']['level'] = 3
            self.assertEqual(recovery.plan_recovery(original, selected, report, domains, excluded)['status'],
                             'layout_candidates_exhausted')
        selected['search'].pop('compact_kitchen')
        with patch.dict(os.environ, {'RHG_COMPACT_KITCHEN': '0'}):
            self.assertEqual(recovery.plan_recovery(original, selected, report, domains, excluded)['status'],
                             'layout_candidates_exhausted')
        with patch.dict(os.environ, {'RHG_COMPACT_KITCHEN': '1'}):
            # Task 017 relaxes the current kitchen before trying available replacements.
            for current in range(3):
                selected['search']['compact_kitchen'] = dict(level=current, room_ids=['kitchen'])
                plan = recovery.plan_recovery(original, selected, report, domains, {})
                self.assertEqual(plan['status'], 'retry_with_compact_kitchen')
                self.assertEqual(plan['compact_kitchen'], dict(level=current+1, room_ids=['kitchen']))
                self.assertNotIn('changed_entity_id', plan)
                self.assertEqual(plan['excluded_by_need'], {})
            selected['search']['compact_kitchen']['level'] = 3
            self.assertEqual(recovery.plan_recovery(original, selected, report, domains, {})['status'],
                             'retry_same_style_function_pool')
            selected['search'].pop('compact_kitchen')
            for obj in (original, selected):
                for entity in obj['entities']:
                    if entity['room_id']=='kitchen':entity['room_id']='bath'
            report['rooms'][1]['room_id']='bath'
            self.assertEqual(recovery.plan_recovery(original, selected, report, domains, excluded)['status'],
                             'layout_candidates_exhausted')
            selected['floor_plan']={'rooms':[dict(room_id='bath', room_type='kitchen')]}
            self.assertEqual(recovery.plan_recovery(original, selected, report, domains, excluded)['status'],
                             'retry_with_compact_kitchen')

    def test_upgrade_adds_explicit_scope_if_prior_config_omitted_it(self):
        original, selected, domains, report, excluded = self.case_data()
        selected['search']['compact_kitchen'] = dict(level=1)
        with patch.dict(os.environ, {'RHG_COMPACT_KITCHEN':'1'}):
            plan = recovery.plan_recovery(original, selected, report, domains, excluded)
        self.assertEqual(plan['compact_kitchen'], dict(level=2, room_ids=['kitchen']))

    def write_case(self, root, max_attempts=4):
        original, selected, domains, report, excluded = self.case_data()
        # Deliberately leave the source request different from the failed native request.
        for name, value in [('source_request.json', original), ('request.json', selected),
                ('qualified_goal_request.json', selected), ('furnishing_fulfillment.json', {}),
                ('runtime.json', {'seed': 1, 'layout_recovery_budget': {'max_attempts': max_attempts}}),
                ('dynamic_selection.json', dict(passed=True, fulfillment={}, case_id='case',
                    request_fingerprint='fingerprint', excluded_by_need=excluded)),
                ('candidate_pool.json', {'report': {'needs': [dict(entity_id=eid,
                    ranked_assets=[{'asset_id': asset} for asset in assets]) for eid, assets in domains.items()]}}),
                ('chain_config.json', dict(generation={'command':['native', '--isolation',str(root)]})),
                ('approved_scene_spec.json', {'entities': []})]:
            recovery.save(root/name, value)
        for name in ('runtime-prep.json', 'robot_task_intent.json', 'deferred_requirements.json',
                     'input_provenance.json', 'desired_scene_spec.json'):
            recovery.save(root/name, {})
        return selected, report

    def patches(self):
        stack = ExitStack()
        stack.enter_context(patch.dict(os.environ, {'RHG_COMPACT_KITCHEN':'1'}))
        stack.enter_context(patch('furnishing_adapter.declare_shell_relations', side_effect=lambda a,b,c,r:r))
        stack.enter_context(patch('requested_shell.project', side_effect=lambda a,b,c:b))
        stack.enter_context(patch.object(recovery, 'copy_placeholder_evidence'))
        stack.enter_context(patch('dynamic_selection.prepare_dynamic_domains', side_effect=AssertionError('must reuse selection')))
        stack.enter_context(patch('selection_pipeline.optimize_selection', side_effect=AssertionError('must preserve selection')))
        return stack

    def test_real_prepare_uses_failed_attempt_request_and_preserves_every_other_field(self):
        import recovery_search_budget as budget
        with tempfile.TemporaryDirectory() as directory, self.patches():
            root=Path(directory)
            selected, report=self.write_case(root)
            runtime=recovery.read(root/'runtime.json')
            runtime['layout_recovery_budget']['search_policy']=budget.POLICY
            recovery.save(root/'runtime.json', runtime)
            original=recovery.read(root/'source_request.json')
            receipt=budget.configure(original, runtime)
            recovery.save(root/'source_request.json',original)
            recovery.save(root/'recovery_search_budget.json',receipt)
            failed=copy.deepcopy(selected)
            failed['search']['compact_kitchen']=dict(level=1,room_ids=['kitchen'])
            failed['search_constraints']=dict(schema='rhg.search-constraints.v1', fixed_entities=[
                dict(entity_id='sofa',room_id='living',center_xy_m=[8,9],asset_id='sofa_a'),
                dict(entity_id='counter',room_id='kitchen',center_xy_m=[1,2],asset_id='counter_a')])
            failed['native_only']='preserve this field'
            attempt=root/'execution/chain/round_01/attempt_01'
            recovery.save(attempt/'request.json',failed)
            feedback=dict(report=report,attempt=str(attempt))
            choice=recovery.prepare_recovery_choice(root,root,feedback,ENGINE,attempt_number=2,
                retry_preparer=recovery._prepare_retry)
            self.assertEqual(choice['status'],'prepared')
            retry=Path(choice['case'])
            expected=copy.deepcopy(failed)
            expected['search']['compact_kitchen']['level']=2
            self.assertEqual(recovery.read(retry/'request.json'),expected)
            self.assertEqual(recovery.read(root/'request.json'),selected)
            self.assertEqual(recovery.read(retry/'dynamic_selection.json')['excluded_by_need']['counter'],
                             ['counter_b','unrelated_exclusion'])
            self.assertEqual(budget.validate(retry),receipt)
            self.assertEqual(recovery.read(retry/'recovery_input.json')['recovery']['compact_kitchen'],
                             expected['search']['compact_kitchen'])

    def test_execution_allows_new_levels_and_bounds_them_by_attempt_budget(self):
        for max_attempts, expected_levels, status in [(2,[0,1],'recovery_attempt_budget_exhausted'),
                (6,[0,1,2,3],'layout_candidates_exhausted')]:
            with self.subTest(max_attempts=max_attempts), tempfile.TemporaryDirectory() as directory, self.patches():
                root=Path(directory)
                _, report=self.write_case(root,max_attempts)
                levels=[]
                def run(case,output):
                    request=recovery.read(case/'request.json')
                    levels.append(request['search'].get('compact_kitchen',{}).get('level',0))
                    scene=output/'chain/round_01/attempt_01/generated/fullhome_asset_v16_000'
                    scene.mkdir(parents=True)
                    native=scene.parents[1]/'request.json'
                    recovery.save(native,request)
                    recovery.save(scene/'joint_search_report.json',dict(report,request_sha256=recovery.sha(native)))
                    clean_failure_receipts(output,scene)
                    return 1
                code=recovery.execute_with_recovery(root,root/'execution',ENGINE,run_attempt=run,
                    retry_preparer=recovery._prepare_retry,audit=lambda *args:None)
                self.assertEqual(code,1)
                self.assertEqual(levels,expected_levels)
                ledger=recovery.read(root/'layout_recovery_execution.json')
                self.assertEqual(ledger['status'],status)
                self.assertEqual([row.get('compact_kitchen', {}).get('level', 0)
                                  for row in ledger['attempts']],expected_levels)
                self.assertEqual(ledger['attempts'][0]['recovery_plan']['compact_kitchen_level'],1)
                if max_attempts==2:
                    self.assertFalse((root/'layout_recovery/attempt_003').exists())

    def test_successful_compact_retry_records_config_and_audits_final_case(self):
        with tempfile.TemporaryDirectory() as directory, self.patches():
            root=Path(directory)
            _, report=self.write_case(root)
            calls=[]
            audited=[]
            def run(case,output):
                calls.append(case)
                if len(calls)==2:
                    return 0
                scene=output/'chain/round_01/attempt_01/generated/fullhome_asset_v16_000'
                scene.mkdir(parents=True)
                native=scene.parents[1]/'request.json'
                recovery.save(native,recovery.read(case/'request.json'))
                recovery.save(scene/'joint_search_report.json',dict(report,request_sha256=recovery.sha(native)))
                clean_failure_receipts(output,scene)
                return 1
            self.assertEqual(recovery.execute_with_recovery(root,root/'execution',ENGINE,
                run_attempt=run,retry_preparer=recovery._prepare_retry,
                audit=lambda case,output:audited.append(case)),0)
            ledger=recovery.read(root/'layout_recovery_execution.json')
            self.assertTrue(ledger['passed'])
            self.assertEqual(ledger['status'],'native_chain_passed')
            self.assertEqual(ledger['attempts'][-1]['compact_kitchen'],dict(level=1,room_ids=['kitchen']))
            self.assertEqual(audited,[calls[-1]])

    def test_custom_kitchen_room_type_comes_from_saved_scene_spec(self):
        with tempfile.TemporaryDirectory() as directory, self.patches():
            root = Path(directory)
            selected, report = self.write_case(root)
            for name in ('source_request.json', 'request.json'):
                request = recovery.read(root / name)
                for entity in request['entities']:
                    if entity['room_id'] == 'kitchen':
                        entity['room_id'] = 'galley'
                recovery.save(root / name, request)
            report['rooms'][1]['room_id'] = 'galley'
            recovery.save(root / 'desired_scene_spec.json',
                          {'rooms': [{'room_id': 'galley', 'room_type': 'kitchen'}]})
            attempt = root / 'native_attempt'
            recovery.save(attempt / 'request.json', recovery.read(root / 'request.json'))
            choice = recovery.prepare_recovery_choice(root, root,
                dict(report=report, attempt=str(attempt)), ENGINE, attempt_number=2,
                retry_preparer=recovery._prepare_retry)
            self.assertEqual(choice['status'], 'prepared')
            self.assertEqual(choice['plan']['compact_kitchen'],
                             dict(level=1, room_ids=['galley']))

    def test_default_success_ledger_has_no_compact_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write_case(root)
            self.assertEqual(recovery.execute_with_recovery(root, root / 'execution', ENGINE,
                run_attempt=lambda *args: 0, audit=lambda *args: None), 0)
            ledger = recovery.read(root / 'layout_recovery_execution.json')
            self.assertNotIn('compact_kitchen', ledger['attempts'][0])

    def test_noncompact_preparation_retains_prior_compact_configuration(self):
        for status in ('retry_same_style_function_pool','retry_with_recorded_layout_gap'):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory, self.patches(), ExitStack() as stack:
                root=Path(directory)
                selected,report=self.write_case(root)
                config=dict(level=2,room_ids=['kitchen'])
                selected['search']['compact_kitchen']=config
                recovery.save(root/'request.json',selected)
                runtime=recovery.read(root/'runtime.json')
                runtime['retrieval_index']='unused_index'
                recovery.save(root/'runtime.json',runtime)
                projected=copy.deepcopy(selected)
                projected['search'].pop('compact_kitchen')
                selection=recovery.read(root/'dynamic_selection.json')
                stack.enter_context(patch('dynamic_selection.prepare_dynamic_domains',return_value=(runtime,projected,selection)))
                stack.enter_context(patch.object(recovery,'project_optional_layout',return_value=(projected,selection)))
                stack.enter_context(patch('furnishing_fulfillment.effective_scene_spec',side_effect=lambda spec,*args:spec))
                stack.enter_context(patch('task_asset_selection.prepared_catalog',return_value=({},None)))
                stack.enter_context(patch('style_candidate_pools.CandidatePoolSession.restore'))
                stack.enter_context(patch('selection_pipeline.optimize_selection',side_effect=lambda request,*args,**kwargs:
                    (request,{'retrieval':{'errors':[]}})))
                plan=dict(status=status,fixed_entities=[],layout_omissions={})
                next_case=root/'retry'
                recovery._prepare_retry(root,root,next_case,plan,
                    dict(report=report,attempt=str(root/'native_attempt')),ENGINE)
                self.assertEqual(recovery.read(next_case/'request.json')['search']['compact_kitchen'],config)


if __name__ == '__main__':
    unittest.main()
