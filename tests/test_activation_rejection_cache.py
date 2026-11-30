"""Persistent asset-intrinsic activation rejections across independent runs."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dynamic_selection import prepare_dynamic_domains

WALL_REASON = 'installation_type_wall_unverified_visual_mount'


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class PersistentActivationRejectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = patch.dict(os.environ, {'RHG_ACTIVATION_NEGATIVE_CACHE': '1'}); env.start(); self.addCleanup(env.stop)
        native = self.root/'engine/source'
        code = native/'scripts/internal/scene_generation/real_assets'
        code.mkdir(parents=True)
        (native/'scripts/prepare_asset_pool.py').write_text('# producer\n')
        for name in ('source_attribute_consumer.py', 'style_attribute_consumer.py', 'annotation_retrieval.py', 'stage_checkpoint.py'):
            (code/name).write_text('# ' + name + '\n')
        self.code = code
        self.spec = self.root/'attribute_releases.json'
        self.records = self.root/'records.jsonl'; self.records.write_text('{"record_id":"fixture"}\n')
        self.delivery = self.root/'delivery.json'
        self.delivery.write_text(json.dumps({'artifacts': {'records.jsonl': {
            'uri': str(self.records), 'sha256': _sha(self.records)}}}))
        self.spec.write_text(json.dumps({'schema':'rhg.attribute_release_set.v1',
            'releases':[{'delivery':str(self.delivery),'sha256':_sha(self.delivery)}]}))
        self.glb = {aid: self.root/(aid + '.glb') for aid in ('wall', 'floor')}
        for aid, path in self.glb.items():
            path.write_bytes(b'glb-' + aid.encode())
        self.runtime = dict(annotation_index='fixture.sqlite', artifact_cache_root=str(self.root/'cache'),
                            native_source_root=str(native), attribute_release=str(self.spec))
        self.runs = 0

    def raw(self, aid):
        path = self.glb[aid]
        return json.dumps({'asset_id': aid, 'canonical_path': str(path), 'runtime_path': str(path),
                           'asset_sha256': _sha(path)}, sort_keys=True)

    def rejection(self, row, error=None):
        aid = row['asset_id']
        basis = dict(release_delivery=str(self.delivery), release_delivery_sha256=_sha(self.delivery),
                     records_sha256=json.loads(self.delivery.read_text())['artifacts']['records.jsonl']['sha256'], source_record_id='record-' + aid,
                     source_sha256=_sha(self.glb[aid]), runtime_sha256=_sha(self.glb[aid]),
                     canonical_transform=[1., 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
                     installation_status='inferred', installation_type='wall', physical_qualified=False)
        return dict(asset_id=aid, entity_id=row['entity_id'], activation_status='failed', error_type='ValueError',
                    error=error or 'installation_preparation_rejected: ' + WALL_REASON,
                    installation_preparation_precheck=dict(schema='rhg.early_installation_check.v1',
                        entity_id=row['entity_id'], asset_id=aid, reason=WALL_REASON, source_installation=None,
                        metadata_basis=basis, scope='source_installation_evidence_only; final_native_geometry_required'))

    def run_case(self, *, category='mirror', error=None, catalog_extra=None, legacy_record=None):
        """One independent controller run; 'wall' always fails, 'floor' prepares."""
        self.runs += 1
        case = self.root/('case-%d' % self.runs); case.mkdir()
        catalog = dict(catalog_extra or {}); events = []
        request = dict(entities=[dict(entity_id='child', category=category, role='mirror', room_id='bath')],
                       furniture=[dict(entity_id='child')], relations=[])
        spec = dict(rooms=[dict(room_id='bath', bounds_m=[0., 0., 3., 3.])], style={})
        def retrieve(index, needs, **kw):
            excluded = set(needs[0].get('exclude_asset_ids', []))
            ids = [aid for aid in ('wall', 'floor') if aid not in excluded][:1]
            hits = [dict(asset_id=aid, raw_record_json=self.raw(aid),
                         raw_record_sha256=hashlib.sha256(self.raw(aid).encode()).hexdigest(),
                         style_status='style_not_requested') for aid in ids]
            if legacy_record is not None:
                for hit in hits: hit['source_release_record_id'] = legacy_record
            return dict(status='ok', errors=[], needs=[dict(entity_id='child', ranked_assets=copy.deepcopy(hits),
                        hits=hits, full_match_count=len(ids), status='candidates_found')])
        def bind(runtime, source):
            out = copy.deepcopy(source)
            for rule in out['furniture']:
                refs = [k for k, c in catalog.items() if c['asset_id'] not in ('wall',)]
                rule.update(candidate_record_ids=refs, candidate_asset_ids=[catalog[k]['asset_id'] for k in refs])
            return out, dict(passed=True, empty_entities=[])
        def activate(runtime, rows, output):
            events.append([r['asset_id'] for r in rows]); assets = []
            for r in rows:
                if r['asset_id'] == 'wall':
                    assets.append(self.rejection(r, error))
                else:
                    catalog[r['asset_id']] = dict(asset_id=r['asset_id'], dimensions_m=[.6, .05, .8])
                    assets.append(dict(asset_id=r['asset_id'], entity_id=r['entity_id'],
                                       activation_status='prepared', candidate_key=r['asset_id']))
            return dict(status='partial', assets=assets)
        updated_runtime, _, report = prepare_dynamic_domains(copy.deepcopy(self.runtime), request, spec, case, seed=1,
            max_rounds=6, retrieve=retrieve, bind=bind, load_catalog=lambda runtime: catalog,
            activate=activate, qualify=lambda *a: None, installation_bind=lambda result, cat: (result, {}))
        self.last_runtime = updated_runtime
        return report, events

    def skipped(self, report):
        return [r for row in report['rounds'] for r in row.get('qualification_rejections', [])
                if r.get('reason') == 'persistent_prior_activation_rejection']

    def test_second_run_skips_asset_intrinsic_rejection_with_provenance(self):
        first, events = self.run_case()
        self.assertEqual(events, [['wall'], ['floor']]); self.assertTrue(first['passed'])
        second, events = self.run_case()
        self.assertEqual(events, [['floor']]); self.assertTrue(second['passed'])
        [skip] = self.skipped(second)
        self.assertEqual(skip['asset_id'], 'wall')
        self.assertEqual(skip['original_error'], 'installation_preparation_rejected: ' + WALL_REASON)
        self.assertTrue(skip['preparation_avoided'])
        self.assertTrue(skip['cache_origin']['activation_report'].startswith(str(self.root/'case-1')))
        self.assertTrue(Path(skip['cache_record']).is_file())
        self.assertIn('wall', second['excluded_by_need']['child'])

    def test_changed_source_bytes_or_release_or_code_invalidate(self):
        self.run_case()
        self.glb['wall'].write_bytes(b'glb-wall-v2')
        self.assertEqual(self.run_case()[1][0], ['wall'])          # re-recorded for new bytes
        changed_spec = json.loads(self.spec.read_text()); changed_spec['revision'] = 2
        self.spec.write_text(json.dumps(changed_spec))
        self.assertEqual(self.run_case()[1][0], ['wall'])
        (self.code/'source_attribute_consumer.py').write_text('# changed verdict code\n')
        self.assertEqual(self.run_case()[1][0], ['wall'])
        self.assertEqual(self.run_case()[1][0], ['floor'])         # stable inputs hit again

    def test_corrupt_record_is_a_miss_not_a_failure(self):
        self.run_case()
        [record] = (self.root/'cache/activation_rejections/v1').glob('*.json')
        for text in ('{not json', json.dumps(dict(json.loads(record.read_text()), reason='other_reason'))):
            record.write_text(text)
            report, events = self.run_case()
            self.assertEqual(events[0], ['wall']); self.assertFalse(self.skipped(report))

    def test_context_or_unknown_errors_are_never_persisted(self):
        for error in ('native_finalize_rejected_or_quarantined_source',
                      'installation_preparation_rejected: installation_parent_wall_anchor_missing'):
            self.run_case(error=error)
            self.assertFalse(list((self.root/'cache').rglob('*.json')))
        self.assertEqual(self.run_case(error=error)[1][0], ['wall'])

    def test_entity_outside_installation_gate_is_not_skipped(self):
        self.run_case()
        report, events = self.run_case(category='toilet')
        self.assertEqual(events[0], ['wall']); self.assertFalse(self.skipped(report))

    def test_source_already_in_prepared_pool_is_not_skipped(self):
        self.run_case()
        report, events = self.run_case(catalog_extra={'w': dict(asset_id='wall', dimensions_m=[.6, .05, .8])})
        self.assertEqual(events[0], ['wall']); self.assertFalse(self.skipped(report))

    def test_disabled_by_environment(self):
        self.run_case()
        with patch.dict(os.environ, {'RHG_ACTIVATION_NEGATIVE_CACHE': '0'}):
            self.assertEqual(self.run_case()[1][0], ['wall'])


    def test_mutated_record_payload_invalidates_even_if_delivery_unchanged(self):
        self.run_case()
        self.records.write_text('{"record_id":"changed"}\n')
        report, events = self.run_case()
        self.assertEqual(events[0], ['wall'])
        self.assertFalse(self.skipped(report))

    def test_release_set_checks_other_members_for_changed_or_ambiguous_data(self):
        catalog = self.root/'catalog.json'
        catalog.write_text(json.dumps({'schema': 'rhg.attribute_release_set.v1',
            'releases': [{'delivery': str(self.delivery), 'sha256': _sha(self.delivery)}]}))
        original = self.delivery
        self.delivery = catalog
        # Use a direct realistic basis with a catalog pointer and selected hash.
        records_hash = _sha(self.records)
        original_rejection = self.rejection
        def rejection(row, error=None):
            self.delivery = original
            try:
                asset = original_rejection(row, error)
            finally:
                self.delivery = catalog
            asset['installation_preparation_precheck']['metadata_basis'].update(
                release_delivery=str(catalog), release_delivery_sha256=_sha(catalog),
                records_sha256=records_hash)
            return asset
        self.rejection = rejection
        self.run_case()
        self.assertEqual(self.run_case()[1], [['floor']])
        original.write_text('{"artifacts":{}}\n')
        self.assertIsNone(__import__('activation_rejection_cache').lookup(self.runtime,
            dict(asset_id='wall', role='mirror', raw_record_json=self.raw('wall'),
                 raw_record_sha256=hashlib.sha256(self.raw('wall').encode()).hexdigest(),
                 activation_entity={'category':'mirror'})))

    def test_cache_write_failure_does_not_fail_generation(self):
        with patch('activation_rejection_cache.os.replace', side_effect=OSError('read only')):
            report, events = self.run_case()
        self.assertTrue(report['passed'])
        self.assertEqual(events, [['wall'], ['floor']])
        self.assertFalse(list((self.root/'cache').rglob('*.tmp')))



    def test_disabled_policy_survives_recovery_environment_cleanup(self):
        self.run_case()
        with patch.dict(os.environ, {'RHG_ACTIVATION_NEGATIVE_CACHE': '0'}):
            self.assertEqual(self.run_case()[1][0], ['wall'])
        self.assertIs(self.last_runtime['activation_negative_cache'], False)
        self.runtime = self.last_runtime
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(self.run_case()[1][0], ['wall'])

    def test_other_runtime_release_member_cannot_change_behind_cached_rejection(self):
        extra_records = self.root/'other_records.jsonl'; extra_records.write_text('{}\n')
        extra_delivery = self.root/'other_delivery.json'
        extra_delivery.write_text(json.dumps({'artifacts': {'records.jsonl': {
            'uri':str(extra_records), 'sha256':_sha(extra_records)}}}))
        spec = json.loads(self.spec.read_text())
        spec['releases'].append({'delivery':str(extra_delivery),'sha256':_sha(extra_delivery)})
        self.spec.write_text(json.dumps(spec))
        self.run_case()
        self.assertEqual(self.run_case()[1], [['floor']])
        extra_records.write_text('{"new":"unpublished data"}\n')
        report, events = self.run_case()
        self.assertEqual(events[0], ['wall'])
        self.assertFalse(self.skipped(report))



    def test_changed_legacy_record_selector_requires_fresh_activation(self):
        self.run_case()
        self.assertEqual(self.run_case(legacy_record='different-published-variant')[1][0], ['wall'])
        self.assertEqual(self.run_case(legacy_record='different-published-variant')[1], [['floor']])
        self.runtime['activation_max_published_variants'] = 8
        self.assertEqual(self.run_case(legacy_record='different-published-variant')[1][0], ['wall'])


if __name__ == '__main__':
    unittest.main()
