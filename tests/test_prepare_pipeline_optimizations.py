"""Unit tests for prepare-pipeline cache, digest propagation, and parallel activation."""
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import native_asset_activation as activation
import native_layout_cache_extension as layout_cache


def _make_pool(path: Path, rows: list[tuple[str, str, dict, dict, dict]]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute(
            'CREATE TABLE candidates('
            'candidate_key TEXT PRIMARY KEY, asset_id TEXT, '
            'candidate_json TEXT, geometry_json TEXT, support_json TEXT)'
        )
        db.executemany(
            'INSERT INTO candidates VALUES(?,?,?,?,?)',
            [(k, aid, json.dumps(c), json.dumps(g), json.dumps(s)) for k, aid, c, g, s in rows],
        )


class PreparePipelineOptimizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_layout_cache_worker_ships_persistent_digest(self):
        dest = self.root / 'worker'
        with patch.object(layout_cache, '_run', side_effect=RuntimeError('worker sentinel')):
            updates, report = layout_cache.ensure_layout_caches(
                {'python': 'python3', 'layout_cache_timeout_s': 30},
                {'furniture': []},
                dest,
            )
        self.assertEqual(updates, {})
        self.assertFalse(report['passed'])
        self.assertTrue((dest / 'persistent_digest.py').is_file())
        self.assertTrue((dest / 'native_asset_activation.py').is_file())
        self.assertTrue((dest / 'native_layout_cache_extension.py').is_file())

    def test_select_rows_indexed_matches_all_filters_and_errors(self):
        rows = {}
        for i in range(100):
            key = f'rec-{i:03d}'
            aid = f'asset-{i // 2:03d}'
            cand = {
                'asset_id': aid,
                'asset_sha256': f'sha-{i}',
                'runtime_sha256': f'rsha-{i}',
                'canonical_transform': [1, 0, 0, i],
            }
            rows[key] = (key, aid, json.dumps(cand), '{}', '{}')
        # Also include a row without raw[1] populated to verify fallback.
        rows['rec-unindexed'] = (
            'rec-unindexed', '',
            json.dumps({'asset_id': 'asset-special', 'asset_sha256': 'x', 'runtime_sha256': 'y',
                        'canonical_transform': [1]}),
            '{}', '{}',
        )
        request = {
            'furniture': [
                {'entity_id': 'e1', 'asset_id': 'asset-005', 'record_id': 'rec-010', 'source_sha256': 'sha-10'},
                {'entity_id': 'e2', 'candidate_asset_ids': ['asset-020', 'asset-021'],
                 'candidate_record_ids': ['rec-040', 'rec-043']},
                {'entity_id': 'e3', 'asset_id': 'asset-special'},
            ]
        }
        selected = layout_cache._select_rows(rows, request)
        self.assertEqual(set(selected), {'rec-010', 'rec-040', 'rec-043', 'rec-unindexed'})

        with self.assertRaisesRegex(ValueError, 'admitted_records_unavailable'):
            layout_cache._select_rows(rows, {
                'furniture': [{'entity_id': 'e2', 'candidate_asset_ids': ['asset-020'],
                               'candidate_record_ids': ['rec-040', 'rec-missing']}]
            })

    def test_parallel_activation_runs_concurrently_and_preserves_order(self):
        n = 4
        rows = []
        for i in range(n):
            rows.append({
                'asset_id': f'asset_{i}',
                'entity_id': f'entity_{i}',
                'role': 'chair',
                'asset_sha256': f'{i}' * 64,
                'runtime_sha256': f'{i}' * 64,
                'canonical_transform': [1, 0, 0, 1],
                'canonical_front_axis': '+Y',
                'pool_candidate_key': f'key_{i}',
                'catalog_roles': ['chair'],
                'activation_discovery': {},
                'source_release_record_id': f'rel_{i}',
            })

        active = 0
        max_active = 0
        lock = threading.Lock()

        def fake_prepare(runtime, row, release, out_dir, native, deadline):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.08)
            with lock:
                active -= 1
            pool = Path(out_dir) / 'prepared_assets.sqlite3'
            _make_pool(pool, [(row['pool_candidate_key'], row['asset_id'], row, {'dimensions_m': [0.5, 0.5, 0.8]}, {})])
            return pool

        native = SimpleNamespace(
            root=self.root,
            signature='sig',
            support_signature='sup',
            version='Blender',
            validate_row=lambda c, g, s: None,
            eligibility=lambda c, r, entity=None: {'eligible': True, 'reason': None},
        )
        runtime = {'prepared_asset_pool': 'mock', 'attribute_release': 'mock', 'activation_workers': 4}
        with patch.object(activation, '_native_context', return_value=native), \
             patch.object(activation, '_checked_pool', return_value={'source_metadata_identity': 'id'}), \
             patch.object(activation, '_release_records', return_value={r['asset_id']: [] for r in rows}), \
             patch.object(activation, '_rows', side_effect=lambda p: [] if str(p) == 'mock' else activation._rows.__wrapped__(p) if hasattr(activation._rows, '__wrapped__') else sqlite3.connect(p).execute('SELECT candidate_key,asset_id,candidate_json,geometry_json,support_json FROM candidates ORDER BY candidate_key').fetchall()), \
             patch.object(activation, '_stage_candidate', side_effect=lambda d, rels, rt: (d, {'delivery': 'd', 'sha256': 's'})), \
             patch('early_surface_precheck.check_before_preparation', return_value=None), \
             patch('early_installation_precheck.check_before_preparation', return_value=None), \
             patch.object(activation, '_prepare_one', side_effect=fake_prepare), \
             patch.object(activation, '_seal', return_value={'sealed': True}) as seal:
            report = activation._activate_candidates(runtime, rows, self.root / 'out')

        self.assertEqual(report['status'], 'completed')
        self.assertEqual(report['prepared_count'], n)
        self.assertEqual([a['asset_id'] for a in report['assets']], [f'asset_{i}' for i in range(n)])
        self.assertGreaterEqual(max_active, 2, 'Expected concurrent preparation across workers')
        # Verify fresh pools passed to _seal in exact deterministic index order.
        fresh_pools = seal.call_args[0][2]
        self.assertEqual([Path(p).parent.name for p in fresh_pools], [f'{i:04d}' for i in range(n)])


if __name__ == '__main__':
    unittest.main()
