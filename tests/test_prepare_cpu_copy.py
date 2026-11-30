"""Prepare copy reductions preserve values and caller-owned evidence."""
import copy
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')
sys.path[:0] = [str(ROOT / 'engine/source/scripts/internal/scene_generation/real_assets'),
               str(ROOT / 'engine'), str(ROOT)]
import source_admission_precheck as precheck
import style_candidate_pools as pools


class CopyWitness:
    """Record otherwise invisible copying of discarded or unused metadata."""
    def __init__(self):
        self.copies = 0

    def __deepcopy__(self, memo):
        self.copies += 1
        return self


def legacy_pool_reuse(report, needs, excluded=()):
    """Original full-copy/filter behavior, independent of optimized code."""
    wanted = {row['entity_id']: row for row in needs}
    result = copy.deepcopy(report)
    result['needs'] = [row for row in result['needs'] if row['entity_id'] in wanted]
    for row in result['needs']:
        blocked = set(excluded) | set(wanted[row['entity_id']].get('exclude_asset_ids', []))
        for key in ('ranked_assets', 'hits', 'unresolved_assets'):
            row[key] = [hit for hit in row.get(key, []) if hit['asset_id'] not in blocked]
        row['available_count'] = len(row['ranked_assets'])
        row['excluded_count'] = len(blocked)
        row['status'] = 'candidates_found' if row['ranked_assets'] else 'no_candidates'
        row['hits_truncated'] = len(row['ranked_assets']) > len(row['hits'])
    return result


class CandidatePoolCopyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.index = Path(self.tmp.name) / 'index'
        self.index.write_text('snapshot')
        self.needs = [dict(entity_id='chair'), dict(entity_id='table')]
        hit = dict(asset_id='keep', rank=0, evidence={'dimensions': [1, 2, 3]})
        rejected = dict(asset_id='reject', rank=1, evidence={'dimensions': [4, 5, 6]})
        self.report = dict(status='ok', errors=[], receipt={'labels': ['original']}, needs=[
            dict(entity_id='chair', ranked_assets=[hit, rejected], hits=[hit],
                 unresolved_assets=[rejected], metadata={'labels': ['chair']},
                 available_count=2, status='candidates_found'),
            dict(entity_id='table', ranked_assets=[dict(asset_id='table-asset')], hits=[]),
        ])
        self.session = pools.CandidatePoolSession(lambda *args, **kwargs: self.report)
        self.session(self.index, self.needs, seed=7)

    def test_reuse_matches_original_values_for_subsets_exclusions_and_empty_domains(self):
        for needs, excluded in [
            (self.needs, ()),
            ([self.needs[1], self.needs[0]], ()),
            ([dict(entity_id='chair', exclude_asset_ids=['reject'])], ()),
            ([dict(entity_id='chair', exclude_asset_ids=['keep', 'reject'])], ['unknown']),
            ([], ()),
        ]:
            with self.subTest(needs=needs, excluded=excluded):
                expected = legacy_pool_reuse(self.session.report, needs, excluded)
                self.assertEqual(self.session(self.index, needs, seed=7,
                                              exclude_asset_ids=excluded), expected)

    def test_reuse_copies_only_requested_surviving_assets(self):
        discarded_need = CopyWitness()
        discarded_asset = CopyWitness()
        self.session.report['needs'][1]['payload'] = discarded_need
        self.session.report['needs'][0]['ranked_assets'][1]['payload'] = discarded_asset
        result = self.session(self.index, [dict(entity_id='chair', exclude_asset_ids=['reject'])], seed=7)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(discarded_need.copies, 0, 'unrequested need was copied')
        self.assertEqual(discarded_asset.copies, 0, 'excluded asset was copied')

    def test_nested_return_mutation_never_changes_session_or_other_return(self):
        before = copy.deepcopy(self.session.report)
        first = self.session(self.index, self.needs, seed=7)
        second = self.session(self.index, self.needs, seed=7)
        expected = copy.deepcopy(second)
        first['receipt']['labels'].append('caller')
        first['needs'][0]['metadata']['labels'].clear()
        first['needs'][0]['ranked_assets'][0]['evidence']['dimensions'][0] = 999
        first['needs'][0]['unresolved_assets'][0]['evidence']['dimensions'].append(999)
        self.assertEqual(self.session.report, before)
        self.assertEqual(second, expected)
        self.assertEqual(self.session(self.index, self.needs, seed=7), expected)
        self.assertIs(first['needs'][0]['ranked_assets'][0], first['needs'][0]['hits'][0])

    def test_initial_return_and_authored_needs_remain_isolated(self):
        self.report['needs'][0]['ranked_assets'][0]['evidence']['dimensions'][0] = 999
        self.needs[0]['new_requirement'] = ['caller']
        self.assertEqual(self.session.report['needs'][0]['ranked_assets'][0]['evidence']['dimensions'], [1, 2, 3])
        self.assertNotIn('new_requirement', self.session.initial['chair'])


class SourcePrecheckCopyTests(unittest.TestCase):
    def setUp(self):
        self.matrix = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
        self.row = dict(asset_id='asset', record_id='record', identity={
            'source': dict(status='verified', value=dict(sha256='a' * 64, uri='/source.glb')),
            'runtime': dict(status='verified', value=dict(sha256='b' * 64, uri='/runtime.glb')),
            'canonical_transform': dict(status='measured', value=dict(matrix_row_major=self.matrix)),
        }, attributes={'geometry': dict(status='measured', value={'dimensions_xyz_m': [.1, .1, .2]})})
        self.hit = dict(asset_id='asset')
        self.entity = dict(entity_id='cup', role='cup', room_id='kitchen', metadata={'labels': ['source']})
        self.request = dict(entities=[self.entity], furniture=[dict(entity_id='cup')],
                            tasks=[dict(kind='grasp', subject_entity_id='cup')],
                            relations=[], constraints={'scene': ['untouched']})
        self.evidence = dict(asset_id='asset', source_sha256='a' * 64, runtime_sha256='b' * 64,
                             canonical_transform=self.matrix, authored_source={'has_multiple_objects': False})
        self.seen = []
        outer = self

        class Reader:
            by_asset = {'asset': [outer.row]}

            def consume(self, candidate, request, entity, verify_files=True):
                # Exercise real native request readers, including nested entities/tasks.
                from functional_front_policy import requires_qualified_front
                from semantic_eligibility import candidate_suitability
                outer.seen.append((requires_qualified_front(request, entity),
                                   candidate_suitability(entity, candidate, request, outer.evidence)))
                self.context = entity
                self.request = request
                self.candidate = candidate
                return {}, None

        self.reader = Reader()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch('style_attribute_consumer.load_attribute_releases', return_value=self.reader))
        self.stack.enter_context(patch('semantic_eligibility.source_semantic_evidence', side_effect=lambda *args, **kwargs: copy.deepcopy(self.evidence)))
        self.check = precheck.build_precheck(dict(attribute_release='fixture'))

    def test_unused_request_payload_is_not_copied(self):
        witness = CopyWitness()
        self.request['scene_audit'] = witness
        self.assertIsNone(self.check(self.hit, self.request, self.entity))
        self.assertEqual(self.check.last_result['status'], 'metadata_precheck_passed')
        self.assertEqual(witness.copies, 0)

    def test_original_audit_values_for_pass_reject_and_defer_are_preserved(self):
        # Complete audit snapshots from the original full-request-copy path.
        base = dict(asset_id='asset', entity_id='cup', appearance_qualified=False,
                    current_bytes_verified=False, geometry_qualified=False,
                    collision_qualified=False, scope='source_attribute_metadata_only',
                    source_release_record_id='record')
        qualified_metadata = dict(base, source_sha256='a' * 64, runtime_sha256='b' * 64,
                                  canonical_transform=self.matrix)
        self.assertIsNone(self.check(self.hit, self.request, self.entity))
        self.assertEqual(self.check.last_result, dict(qualified_metadata,
                         status='metadata_precheck_passed', reason=None))
        self.evidence['authored_source']['has_multiple_objects'] = True
        reason = 'task_requires_single_object_source_is_compound'
        self.assertEqual(self.check(self.hit, self.request, self.entity), reason)
        self.assertEqual(self.check.last_result, dict(qualified_metadata, status='rejected', reason=reason))
        self.row['attributes']['geometry']['status'] = 'unknown'
        self.assertIsNone(self.check(self.hit, self.request, self.entity))
        self.assertEqual(self.check.last_result, dict(base, status='deferred',
                         reason='source_precheck_geometry_metadata_pending'))

    def test_native_policy_reads_preserve_request_and_nested_evidence(self):
        before = copy.deepcopy((self.request, self.entity, self.hit, self.row))
        self.assertIsNone(self.check(self.hit, self.request, self.entity))
        self.assertEqual(self.seen, [(False, None)])
        self.assertEqual((self.request, self.entity, self.hit, self.row), before)
        self.assertIsNot(self.reader.request, self.request)
        self.reader.request['extra'] = 'local'
        self.reader.context['metadata']['labels'].clear()
        self.reader.candidate['canonical_transform'][0] = 99
        self.reader.candidate['dimensions_m'][0] = 99
        self.check.last_result['canonical_transform'][0] = 99
        self.assertEqual((self.request, self.entity, self.hit, self.row), before)

    def test_current_nested_request_changes_are_observed_each_call(self):
        self.assertIsNone(self.check(self.hit, self.request, self.entity))
        self.request['tasks'][0]['front_required'] = True
        self.assertIsNone(self.check(self.hit, self.request, self.entity))
        self.assertEqual(self.seen, [(False, None), (True, None)])
        self.evidence['authored_source']['has_multiple_objects'] = True
        self.assertEqual(self.check(self.hit, self.request, self.entity),
                         'task_requires_single_object_source_is_compound')
        self.request['tasks'].clear()
        self.assertIsNone(self.check(self.hit, self.request, self.entity))

    def test_native_release_consumers_do_not_mutate_nested_requests(self):
        from test_style_policy import NativeStylePolicyTests
        from style_attribute_consumer import AttributeReleaseSet
        fixture = NativeStylePolicyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.reader.source_catalog = True
        for field in ('source', 'runtime'):
            fixture.row['identity'][field]['value']['uri'] = str(fixture.file)
        for use_set in (False, True):
            reader = AttributeReleaseSet([fixture.reader]) if use_set else fixture.reader
            for style in (None, 'soft', 'hard'):
                with self.subTest(use_set=use_set, style=style):
                    request = copy.deepcopy(self.request)
                    request['entities'] = [fixture.entity]
                    request['functional_front_policy'] = 'prefer_visual'
                    if style:
                        request.update(style_policy=style, style={'name': 'modern'})
                    before = copy.deepcopy((request, fixture.entity))
                    with patch('style_attribute_consumer.load_attribute_releases', return_value=reader):
                        check = precheck.build_precheck(dict(attribute_release='fixture'))
                    self.assertIsNone(check(dict(asset_id='asset'), request, fixture.entity))
                    expected_status = 'deferred' if style == 'hard' else 'metadata_precheck_passed'
                    self.assertEqual(check.last_result['status'], expected_status)
                    self.assertEqual((request, fixture.entity), before)


if __name__ == '__main__':
    unittest.main()
