"""Same-case reuse of the frozen-shell geometry readback (probe_shell_geometry.py)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = (Path(__file__).resolve().parents[1] / 'src')
sys.path[:0] = [str(ROOT / 'engine/source/scripts/internal/scene_generation/real_assets')]
import shell_geometry_reuse as reuse
from stage_checkpoint import HashMemo, atomic_json, fingerprint

CODE = {'probe_shell_geometry.py': 'a' * 64, 'door_kinematics.py': 'b' * 64}
POLICIES = {'door_design_policy': 'none', 'door_leaf_fallback_policy': 'open_internal_v1'}
BLENDER = {'binary': 'blender', 'version': '5.2.1'}
PLAN = {'rooms': [{'room_id': 'living'}], 'windows': [{'window_id': 'w1', 'wall_orientation': 'H'}]}


def make_baseline(root, *, entities, blend=b'shell-v1', plan=PLAN, scene_id='fullhome_asset_v16_000'):
    root.mkdir(parents=True)
    (root / (scene_id + '.blend')).write_bytes(blend)
    atomic_json(root / 'composition_manifest.runtime.json',
                {'scene_id': scene_id, 'floor_plan': plan, 'entities': entities})
    return root


def probe_output(baseline, memo):
    """What probe_shell_geometry.py writes for ``baseline`` (geometry fields abbreviated)."""
    manifest = json.loads((baseline / 'composition_manifest.runtime.json').read_text())
    blend = baseline / (manifest['scene_id'] + '.blend')
    return {'schema': 'rhg.shell_geometry_input.v1', 'source_blend': str(blend),
            'source_blend_sha256': memo.digest(blend),
            'source_manifest_sha256': memo.digest(baseline / 'composition_manifest.runtime.json'),
            'floor_plan_sha256': fingerprint(manifest['floor_plan']),
            'window_glazing': [{'window_id': 'w1', 'glass_bbox_m': [[0, 0, 1], [1, 0.1, 2]]}],
            'wall_mesh_bounds': {'wall__0': [[0, 0, 0], [5, 0.2, 3]]},
            'source_unchanged': True, 'blender_version': '5.2.1'}


class ShellGeometryReuseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cache = self.root / 'cache' / reuse.REUSE_DIR_NAME
        self.first = make_baseline(self.root / 'a1/_requested_shell', entities=[{'entity_id': 'sofa', 'asset_id': 'x'}])
        self.second = make_baseline(self.root / 'a2/_requested_shell', entities=[{'entity_id': 'sofa', 'asset_id': 'y'}])

    def key(self, baseline, **overrides):
        args = dict(code_identity=CODE, policies=POLICIES, blender=BLENDER)
        args.update(overrides)
        return reuse.reuse_key(baseline, HashMemo(), **args)

    def fresh(self, baseline, out):
        atomic_json(out, probe_output(baseline, HashMemo()))
        return out

    def test_key_ignores_furniture_but_not_shell_inputs(self):
        self.assertEqual(self.key(self.first), self.key(self.second))
        other_blend = make_baseline(self.root / 'b/_requested_shell', entities=[], blend=b'shell-v2')
        other_plan = make_baseline(self.root / 'c/_requested_shell', entities=[], plan=dict(PLAN, rooms=[]))
        self.assertNotEqual(self.key(self.first), self.key(other_blend))
        self.assertNotEqual(self.key(self.first), self.key(other_plan))
        self.assertNotEqual(self.key(self.first), self.key(self.first, policies=dict(POLICIES, door_design_policy='v2')))
        self.assertNotEqual(self.key(self.first), self.key(self.first, code_identity=dict(CODE, extra='c' * 64)))
        self.assertNotEqual(self.key(self.first), self.key(self.first, blender=dict(BLENDER, version='5.3')))

    def test_hit_writes_exactly_what_a_fresh_probe_would(self):
        key = self.key(self.first)
        reuse.store(self.cache, key, self.fresh(self.first, self.root / 'a1/shell_geometry_input.json'))
        out = self.root / 'a2/shell_geometry_input.json'
        receipt = reuse.materialize(self.cache, key, self.second, HashMemo(), out)
        self.assertIsNotNone(receipt)
        self.assertTrue(receipt['reused'])
        expected = self.root / 'expected.json'
        self.fresh(self.second, expected)
        self.assertEqual(out.read_bytes(), expected.read_bytes())
        sidecar = json.loads(out.with_name(out.name + '.reuse.json').read_text())
        self.assertEqual(sidecar['key'], key)
        self.assertEqual(sidecar['source_readback'], str(self.root / 'a1/shell_geometry_input.json'))

    def test_miss_writes_nothing(self):
        out = self.root / 'a2/shell_geometry_input.json'
        self.assertIsNone(reuse.materialize(self.cache, self.key(self.second), self.second, HashMemo(), out))
        self.assertFalse(out.exists())
        self.assertFalse(out.with_name(out.name + '.reuse.json').exists())

    def test_entry_not_matching_current_baseline_is_rejected(self):
        key = self.key(self.first)
        reuse.store(self.cache, key, self.fresh(self.first, self.root / 'a1/shell_geometry_input.json'))
        changed = make_baseline(self.root / 'd/_requested_shell', entities=[], blend=b'shell-v2')
        out = self.root / 'd/shell_geometry_input.json'
        # Same key forced onto a baseline whose blend differs: digest check must refuse it.
        self.assertIsNone(reuse.materialize(self.cache, key, changed, HashMemo(), out))
        self.assertFalse(out.exists())

    def test_corrupt_or_foreign_entries_are_misses(self):
        key = self.key(self.first)
        self.cache.mkdir(parents=True)
        (self.cache / (key + '.json')).write_text('{not json')
        out = self.root / 'a2/shell_geometry_input.json'
        self.assertIsNone(reuse.materialize(self.cache, key, self.second, HashMemo(), out))
        atomic_json(self.cache / (key + '.json'), {'schema': 'other', 'key': key, 'payload': {}})
        self.assertIsNone(reuse.materialize(self.cache, key, self.second, HashMemo(), out))
        self.assertFalse(out.exists())

    def test_store_is_idempotent_and_refuses_conflicts(self):
        key = self.key(self.first)
        src = self.fresh(self.first, self.root / 'a1/shell_geometry_input.json')
        entry = reuse.store(self.cache, key, src)
        before = entry.read_bytes()
        self.assertEqual(reuse.store(self.cache, key, src), entry)
        self.assertEqual(entry.read_bytes(), before)
        # A later attempt's fresh readback differs only in per-attempt fields: accepted, entry unchanged.
        later = self.fresh(self.second, self.root / 'a2/shell_geometry_input.json')
        self.assertEqual(reuse.store(self.cache, key, later), entry)
        self.assertEqual(entry.read_bytes(), before)
        bad = self.root / 'bad.json'
        payload = probe_output(self.first, HashMemo())
        payload['wall_mesh_bounds'] = {}
        atomic_json(bad, payload)
        with self.assertRaises(ValueError):
            reuse.store(self.cache, key, bad)


if __name__ == '__main__':
    unittest.main()
