"""Failure memory fixtures using only the standard library and temporary files."""
import copy
import json
import multiprocessing
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')
CODE = ROOT / 'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(ROOT), str(CODE)]
from stage_checkpoint import fingerprint

try:
    import layout_failure_memory as target
except ImportError:
    target = None


FLAG = 'RHG_LAYOUT_FAILURE_MEMORY'
SCHEMA = 'rhg.layout_failure_memory.v1'


def _concurrent_record_worker(cache_root, key, worker_id, repetitions, ready, start):
    """Use spawn so file locking is exercised across independent processes."""
    os.environ[FLAG] = '1'
    ready.set()
    if not start.wait(20):
        raise RuntimeError('failure memory writer did not receive its start signal')
    runtime = {'artifact_cache_root': cache_root}
    case = 'case-%d' % worker_id
    for _ in range(repetitions):
        target.record(runtime, key, 'room', 'entity', 'shared', 'out_of_room', case)
    target.record(runtime, key, 'room', 'entity', 'asset-%d' % worker_id,
                  'boundary_rejected', case)


class FailureMemoryTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(target, 'layout_failure_memory implementation is missing')
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / 'cache'
        self.runtime = {'artifact_cache_root': str(self.cache)}
        self.key = fingerprint({'rooms': [{'room_id': 'room', 'polygon': [[0, 0], [4, 0], [4, 3]]}]})
        environment = patch.dict(os.environ, {FLAG: '1'})
        environment.start()
        self.addCleanup(environment.stop)

    def _path(self, runtime=None, key=None):
        return target.memory_file(self.runtime if runtime is None else runtime,
                                  self.key if key is None else key)

    def _record(self, asset='asset', room='room', entity='entity', reason='out_of_room',
                case='case-1', key=None, runtime=None):
        target.record(self.runtime if runtime is None else runtime,
                      self.key if key is None else key, room, entity, asset, reason, case)

    def _failed(self, room='room', entity='entity', key=None, runtime=None):
        return target.failed_assets(self.runtime if runtime is None else runtime,
                                    self.key if key is None else key, room, entity)

    def test_enabled_requires_exact_one(self):
        for value in ('', '0', 'true', 'True', 'yes', 'on', '01', ' 1', '1 '):
            with self.subTest(value=value), patch.dict(os.environ, {FLAG: value}):
                self.assertFalse(target.enabled())
        with patch.dict(os.environ):
            os.environ.pop(FLAG, None)
            self.assertFalse(target.enabled())
        self.assertTrue(target.enabled())

    def test_memory_file_is_a_pure_versioned_path(self):
        expected = self.cache / 'layout_failure_memory' / 'v1' / (self.key + '.json')
        with patch.object(Path, 'mkdir') as mkdir, \
                patch.object(Path, 'open') as path_open, \
                patch('builtins.open') as builtin_open, \
                patch('io.open') as io_open, \
                patch('os.open') as os_open, \
                patch('os.stat') as stat, \
                patch('os.lstat') as lstat:
            self.assertEqual(self._path(), expected)
            self.assertIsNone(target.memory_file({}, self.key))
            self.assertIsNone(target.memory_file({'artifact_cache_root': ''}, self.key))
            self.assertIsNone(target.memory_file({'artifact_cache_root': None}, self.key))
            for operation in (mkdir, path_open, builtin_open, io_open, os_open, stat, lstat):
                operation.assert_not_called()
        self.assertFalse(self.cache.exists())

    def test_disabled_record_and_read_do_no_file_io(self):
        self._record()
        original = self._path().read_bytes()
        for value in ('', '0', 'true'):
            with self.subTest(value=value), patch.dict(os.environ, {FLAG: value}), \
                    patch.object(Path, 'mkdir') as mkdir, \
                    patch.object(Path, 'open') as path_open, \
                    patch('builtins.open') as builtin_open, \
                    patch('io.open') as io_open, \
                    patch('os.open') as os_open:
                self.assertEqual(self._failed(), set())
                self._record(asset='disabled')
                for operation in (mkdir, path_open, builtin_open, io_open, os_open):
                    operation.assert_not_called()
        self.assertEqual(self._path().read_bytes(), original)

    def test_disabled_record_does_not_create_cache(self):
        with patch.dict(os.environ):
            os.environ.pop(FLAG, None)
            self._record()
            self.assertEqual(self._failed(), set())
        self.assertFalse(self.cache.exists())

    def test_missing_cache_root_is_a_noop(self):
        for runtime in ({}, {'artifact_cache_root': ''}, {'artifact_cache_root': None}):
            with self.subTest(runtime=runtime):
                self._record(runtime=runtime)
                self.assertEqual(self._failed(runtime=runtime), set())
        self.assertFalse(self.cache.exists())

    def test_records_merge_count_latest_reason_and_distinct_cases(self):
        self.assertEqual(self._failed(), set())
        self._record(case=self.root / 'case-1')
        self._record(reason='boundary_rejected', case=str(self.root / 'case-1'))
        self._record(reason='overflow_floor_coverage', case=self.root / 'case-2')
        self.assertEqual(self._failed(), {'asset'})
        payload = json.loads(self._path().read_text())
        self.assertEqual(payload['schema'], SCHEMA)
        self.assertEqual(len(payload['records']), 1)
        record = payload['records'][0]
        self.assertEqual({key: record[key] for key in ('room_id', 'entity_id', 'asset_id', 'reason', 'count')},
                         {'room_id': 'room', 'entity_id': 'entity', 'asset_id': 'asset',
                          'reason': 'overflow_floor_coverage', 'count': 3})
        self.assertEqual(set(record['cases']), {str(self.root / 'case-1'), str(self.root / 'case-2')})
        self.assertEqual(len(record['cases']), 2)

    def test_records_are_isolated_by_floor_plan_room_and_entity(self):
        other_key = fingerprint({'rooms': [{'room_id': 'other'}]})
        self._record(asset='selected')
        self._record(asset='other-room', room='other-room')
        self._record(asset='other-entity', entity='other-entity')
        self._record(asset='other-plan', key=other_key)
        self.assertEqual(self._failed(), {'selected'})
        self.assertEqual(self._failed(room='other-room'), {'other-room'})
        self.assertEqual(self._failed(entity='other-entity'), {'other-entity'})
        self.assertEqual(self._failed(key=other_key), {'other-plan'})
        self.assertEqual(self._failed(room='unseen'), set())
        self.assertEqual(self._failed(entity='unseen'), set())

    def test_floor_plan_key_reuses_manifest_fingerprint_across_requests(self):
        manifest = {'floor_plan': {'rooms': [{'room_id': 'r1', 'polygon': [[0, 0], [4, 0], [4, 3]]}],
                                   'doors': [{'room_id': 'r1', 'width_m': .8}]}}
        expected = fingerprint(manifest['floor_plan'])
        requests = [
            {'floor_plan_sha256': expected, 'seed': 3, 'attempt': 1, 'entities': [{'entity_id': 'chair'}]},
            {'floor_plan_sha256': expected, 'seed': 987, 'attempt': 9, 'entities': [{'entity_id': 'table'}]},
            {'floor_plan_sha256': expected, 'variant': 'different-furniture', 'case': '/other/case'},
        ]
        for request in requests:
            with self.subTest(request=request):
                original = copy.deepcopy(request)
                self.assertEqual(target.floor_plan_key(request), expected)
                self.assertEqual(request, original)
        changed = copy.deepcopy(manifest['floor_plan'])
        changed['doors'][0]['width_m'] = 1.2
        self.assertNotEqual(target.floor_plan_key({'floor_plan_sha256': fingerprint(changed)}), expected)

    def test_floor_plan_key_rejects_missing_or_invalid_digest(self):
        for value in (None, '', 'a' * 63, 'a' * 65, 'A' * 64, 'g' * 64, '../plan', 42, {}, []):
            with self.subTest(value=value):
                self.assertIsNone(target.floor_plan_key({'floor_plan_sha256': value}))
        self.assertIsNone(target.floor_plan_key({'seed': 7, 'floor_plan': {'rooms': []}}))

    def test_deprioritize_is_stable_and_preserves_input(self):
        ranked = [{'asset_id': 'bad-a', 'score': 9}, {'asset_id': 'good-a', 'score': 8},
                  {'asset_id': 'bad-b', 'score': 7}, {'asset_id': 'good-b', 'score': 6}]
        original = copy.deepcopy(ranked)
        reordered, deprioritized = target.deprioritize(ranked, {'bad-a', 'bad-b', 'absent'})
        self.assertEqual([row['asset_id'] for row in reordered], ['good-a', 'good-b', 'bad-a', 'bad-b'])
        self.assertEqual(deprioritized, ['bad-a', 'bad-b'])
        self.assertEqual(ranked, original)
        self.assertIsNot(reordered, ranked)
        self.assertEqual(len(reordered), len(ranked))

    def test_deprioritize_keeps_all_failed_candidates_as_fallbacks(self):
        ranked = [{'asset_id': 'a'}, {'asset_id': 'b'}]
        reordered, deprioritized = target.deprioritize(ranked, {'a', 'b'})
        self.assertEqual(reordered, ranked)
        self.assertEqual(deprioritized, ['a', 'b'])
        self.assertEqual(target.deprioritize(ranked, set()), (ranked, []))
        self.assertEqual(target.deprioritize([], {'a'}), ([], []))

    def test_corrupt_json_unknown_schema_or_bad_record_fail_open(self):
        valid = {'room_id': 'room', 'entity_id': 'entity', 'asset_id': 'asset',
                 'reason': 'out_of_room', 'count': 1, 'cases': ['case-1']}
        corrupt = [
            '{broken', '[]', 'null',
            json.dumps({'schema': 'other.v1', 'records': [valid]}),
            json.dumps({'schema': SCHEMA, 'records': {}}),
            json.dumps({'schema': SCHEMA, 'records': [valid, None]}),
            json.dumps({'schema': SCHEMA, 'records': [dict(valid, asset_id=['asset'])]}),
            json.dumps({'schema': SCHEMA, 'records': [dict(valid, count='many')]}),
            json.dumps({'schema': SCHEMA, 'records': [dict(valid, cases='case-1')]}),
        ]
        path = self._path()
        path.parent.mkdir(parents=True)
        for content in corrupt:
            with self.subTest(content=content):
                path.write_text(content)
                self.assertEqual(self._failed(), set())

    def test_unreadable_memory_fails_open(self):
        self._record()
        with patch.object(Path, 'open', side_effect=PermissionError('read denied')):
            self.assertEqual(self._failed(), set())

    def test_write_failure_is_graceful(self):
        self.cache.write_text('cache root is a file')
        self._record()
        self.assertEqual(self._failed(), set())
        self.assertEqual(self.cache.read_text(), 'cache root is a file')

    def test_failed_atomic_replace_preserves_existing_records(self):
        self._record(asset='before')
        original = self._path().read_bytes()
        with patch('os.replace', side_effect=OSError('replace failed')):
            self._record(asset='after')
        self.assertEqual(self._path().read_bytes(), original)
        self.assertEqual(self._failed(), {'before'})

    def test_spawned_writers_preserve_shared_counts_and_unique_records(self):
        context = multiprocessing.get_context('spawn')
        start = context.Event()
        count = 4
        repetitions = 12
        ready = [context.Event() for _ in range(count)]
        workers = [context.Process(target=_concurrent_record_worker,
                                   args=(str(self.cache), self.key, index, repetitions, ready[index], start))
                   for index in range(count)]
        try:
            for worker in workers:
                worker.start()
            for event in ready:
                self.assertTrue(event.wait(20), 'failure memory writer did not become ready')
            start.set()
            for worker in workers:
                worker.join(30)
                self.assertFalse(worker.is_alive(), 'failure memory writer did not finish')
                self.assertEqual(worker.exitcode, 0, 'failure memory writer crashed')
        finally:
            start.set()
            for worker in workers:
                if worker.is_alive():
                    worker.terminate()
                if worker.pid is not None:
                    worker.join(5)
        payload = json.loads(self._path().read_text())
        self.assertEqual(payload['schema'], SCHEMA)
        records = {row['asset_id']: row for row in payload['records']}
        expected_assets = {'shared'} | {'asset-%d' % index for index in range(count)}
        self.assertEqual(self._failed(), expected_assets)
        self.assertEqual(len(payload['records']), count + 1)
        self.assertEqual(set(records), expected_assets)
        self.assertEqual(records['shared']['count'], count * repetitions)
        self.assertEqual(set(records['shared']['cases']), {'case-%d' % index for index in range(count)})
        self.assertEqual(len(records['shared']['cases']), count)
        for index in range(count):
            self.assertEqual(records['asset-%d' % index]['count'], 1)

class FailureMemoryIntegrationTests(unittest.TestCase):
    def setUp(self):
        import layout_failure_memory
        self.memory = layout_failure_memory
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.runtime = dict(annotation_index='unused', artifact_cache_root=str(self.root/'cache'))
        self.manifest = {'seed': 1, 'floor_plan': {'rooms': [
            {'room_id': 'living', 'name': '客厅', 'bounds_m': [0, 0, 8.6, 5.5]}]}}
        self.key = fingerprint(self.manifest['floor_plan'])
        self.env = patch.dict(os.environ, {'RHG_LAYOUT_FAILURE_MEMORY': '1'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def select(self, *, seed=2, pinned=None, order=('new', 'old'), rejected=()):
        import contextlib
        import copy
        import io
        from dynamic_selection import prepare_dynamic_domains
        from test_dynamic_selection import fixture, discovery
        request, spec, catalog = fixture()
        request['floor_plan_sha256'] = self.key
        if pinned:
            request['furniture'][0]['asset_id'] = pinned
        def bind(rt, req):
            result = copy.deepcopy(req)
            result['furniture'][0].update(candidate_asset_ids=list(catalog), candidate_record_ids=list(catalog))
            return result, dict(passed=True, empty_entities=[])
        def precheck(hit, *args):
            return 'test_rejection' if hit['asset_id'] in rejected else None
        with contextlib.redirect_stdout(io.StringIO()):
            return prepare_dynamic_domains(self.runtime, request, spec, self.root/('select_'+str(seed)), seed=seed,
                retrieve=lambda *a, **kw: discovery(order, order), bind=bind,
                load_catalog=lambda rt: catalog, qualify=lambda *a: None, source_precheck=precheck)

    def recover(self, plan=None, failed_rule=None):
        import layout_recovery as recovery
        from test_dynamic_selection import fixture
        original, _, _ = fixture()
        original['floor_plan_sha256'] = self.key
        selected = json.loads(json.dumps(original))
        selected['furniture'][0].update(candidate_asset_ids=['old'], candidate_record_ids=['old'])
        case = self.root/'failed_case'
        native = case/'execution/chain/round_00/attempt_00'
        native_request = json.loads(json.dumps(selected))
        native_request['furniture'] = [dict(entity_id='sofa', **(failed_rule if failed_rule is not None else
                                                               dict(candidate_asset_ids=['new'], asset_id='old')))]
        for path, value in [
            (case/'source_request.json', original), (case/'request.json', selected),
            (case/'runtime.json', self.runtime), (case/'dynamic_selection.json', {'excluded_by_need': {}}),
            (case/'candidate_pool.json', {'report': {'needs': [dict(entity_id='sofa', ranked_assets=[{'asset_id':'new'}, {'asset_id':'old'}])]}}),
            (native/'request.json', native_request)]:
            recovery.save(path, value)
        if plan is None:
            plan = dict(status='retry_same_style_function_pool', native_failure_status='search_budget_exhausted',
                        failed_room_id='living', changed_entity_id='sofa')
        def prepare(*args):
            return args[2]/'execution'
        with patch.object(recovery, 'plan_recovery', return_value=plan), \
                patch('bedside_recovery.recommend_bedside_sources', return_value=None), \
                patch('layout_recovery_evidence.omission_evidence', return_value={}):
            recovery.prepare_recovery_choice(case, case, {'report': {}, 'attempt': str(native)}, self.root/'engine',
                                             attempt_number=2, retry_preparer=prepare)
        return case

    def test_record_and_selection_use_same_manifest_key_across_seeds(self):
        with patch.object(self.memory, 'floor_plan_key', wraps=self.memory.floor_plan_key) as key_fn:
            case = self.recover()
            _, request, report = self.select(seed=987)
        self.assertEqual(key_fn.call_count, 2)
        self.assertTrue(all(call.args[0]['floor_plan_sha256'] == self.key for call in key_fn.call_args_list))
        self.assertTrue(report['passed'])
        self.assertEqual(request['furniture'][0]['candidate_asset_ids'], ['old'])
        self.assertEqual(report['rounds'][0]['failure_memory_deprioritized'], {'sofa': ['new']})
        records = json.loads(self.memory.memory_file(self.runtime, self.key).read_text())['records']
        self.assertEqual([(r['asset_id'], r['cases']) for r in records], [('new', [str(case.resolve())])])
        # Seeds and unrelated manifest fields do not enter this identity.
        self.manifest['seed'] = 987
        self.assertEqual(fingerprint(self.manifest['floor_plan']), self.key)

    def test_remembered_assets_remain_available_when_only_choice_or_pinned(self):
        self.memory.record(self.runtime, self.key, 'living', 'sofa', 'new', 'failure', 'earlier')
        for seed, kwargs in enumerate((dict(order=('new',)), dict(pinned='new'), dict(rejected=('old',))), 10):
            with self.subTest(kwargs=kwargs):
                _, request, report = self.select(seed=seed, **kwargs)
                self.assertTrue(report['passed'])
                self.assertEqual(request['furniture'][0]['candidate_asset_ids'], ['new'])

    def test_disabled_integration_does_not_lookup_record_or_calculate_key(self):
        with patch.dict(os.environ, {'RHG_LAYOUT_FAILURE_MEMORY': '0'}), \
                patch.object(self.memory, 'record', side_effect=AssertionError('write')) as record, \
                patch.object(self.memory, 'failed_assets', side_effect=AssertionError('read')) as lookup, \
                patch.object(self.memory, 'floor_plan_key', side_effect=AssertionError('key')) as key:
            self.recover()
            _, request, report = self.select()
            record.assert_not_called()
            lookup.assert_not_called()
            key.assert_not_called()
        self.assertEqual(request['furniture'][0]['candidate_asset_ids'], ['new'])
        self.assertNotIn('failure_memory_deprioritized', report['rounds'][0])
        self.assertFalse((self.root/'cache/layout_failure_memory').exists())

    def test_recovery_records_only_required_status_and_nonempty_identifiers(self):
        base = dict(status='retry_same_style_function_pool', native_failure_status='search_budget_exhausted',
                    failed_room_id='living', changed_entity_id='sofa')
        cases = [dict(status='layout_candidates_exhausted'), dict(native_failure_status='collision'),
                 dict(failed_room_id=None), dict(changed_entity_id=None),
                 dict(status='retry_with_recorded_layout_gap', layout_omitted_entity_ids=['sofa'])]
        for overrides in cases:
            with self.subTest(overrides=overrides), patch.object(self.memory, 'record') as record:
                self.recover(plan=dict(base, **overrides))
                record.assert_not_called()
        with patch.object(self.memory, 'record') as record:
            self.recover(plan=dict(base, native_failure_status='infeasible_on_declared_pose_grid'))
            record.assert_called_once()

    def test_failed_request_asset_fallback_and_ambiguity(self):
        cases = [({'candidate_asset_ids': ['new'], 'asset_id': 'old'}, 'new'),
                 ({'asset_id': 'old'}, 'old'),
                 ({'candidate_asset_ids': [], 'asset_id': 'old'}, 'old'),
                 ({'candidate_asset_ids': ['new', 'old'], 'asset_id': 'old'}, None),
                 ({}, None)]
        for rule, expected in cases:
            with self.subTest(rule=rule), patch.object(self.memory, 'record') as record:
                self.recover(failed_rule=rule)
                if expected is None:
                    record.assert_not_called()
                else:
                    record.assert_called_once()
                    self.assertEqual(record.call_args.args[4], expected)

    def test_retry_environment_preserves_opt_in_and_restores_caller(self):
        import layout_recovery as recovery
        engine = (Path(__file__).resolve().parents[1] / 'src')/'engine'
        with patch.object(recovery, '_prepare_retry', side_effect=lambda *a: os.environ.get('RHG_LAYOUT_FAILURE_MEMORY')):
            actual = recovery.prepare_retry(self.root, self.root, self.root/'retry', {}, {}, engine)
        self.assertEqual(actual, '1')
        self.assertEqual(os.environ['RHG_LAYOUT_FAILURE_MEMORY'], '1')

    def test_unreadable_native_request_does_not_record_previous_case_asset(self):
        import layout_recovery as recovery
        plan = dict(status='retry_same_style_function_pool', native_failure_status='search_budget_exhausted',
                    failed_room_id='living', changed_entity_id='sofa')
        selected = {'furniture': [{'entity_id': 'sofa', 'candidate_asset_ids': ['old']}]}
        attempt = self.root/'native_attempt'
        attempt.mkdir()
        for content in (None, '{broken'):
            if content is not None:
                (attempt/'request.json').write_text(content)
            with self.subTest(content=content), patch.object(self.memory, 'record') as record:
                recovery._record_layout_failure(self.runtime, {'floor_plan_sha256': self.key}, selected,
                                                plan, self.root, {'attempt': str(attempt)})
                record.assert_not_called()


if __name__ == '__main__':
    unittest.main()
