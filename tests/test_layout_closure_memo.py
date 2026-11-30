"""Task 004 helpers: closure verdict memo and parse dedupe (no Blender, no native context)."""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')
sys.path[:0] = [str(ROOT), str(ROOT / 'engine/source/scripts/internal/scene_generation/real_assets')]
import native_layout_cache_extension as target
import layout_surface_feedback
import floor_body_geometry
from stage_checkpoint import fingerprint


class ClosureMemoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_memo_dir_requires_cache_root(self):
        self.assertIsNone(target._closure_memo_dir({}))
        self.assertEqual(target._closure_memo_dir({'artifact_cache_root': str(self.root)}),
                         self.root.resolve() / 'layout_closure_memo' / 'v1')

    def test_memo_file_depends_on_every_digest_and_path(self):
        d = self.root / 'memo'
        base = {'/a': '1' * 64, '/b': '2' * 64}
        f = target._closure_memo_file(d, base)
        self.assertEqual(f.parent, d)
        self.assertEqual(f, target._closure_memo_file(d, dict(reversed(list(base.items())))))
        self.assertNotEqual(f, target._closure_memo_file(d, dict(base, **{'/b': '3' * 64})))
        self.assertNotEqual(f, target._closure_memo_file(d, dict(base, **{'/c': '4' * 64})))
        self.assertNotEqual(f, target._closure_memo_file(d, {'/a': '1' * 64}))

    def test_verdict_key_covers_all_inputs(self):
        k = target._verdict_key('r1', '{"asset_id":"x"}', parent=True, floor=False, require_obstacles=True)
        for other in (target._verdict_key('r2', '{"asset_id":"x"}', parent=True, floor=False, require_obstacles=True),
                      target._verdict_key('r1', '{"asset_id":"y"}', parent=True, floor=False, require_obstacles=True),
                      target._verdict_key('r1', '{"asset_id":"x"}', parent=False, floor=False, require_obstacles=True),
                      target._verdict_key('r1', '{"asset_id":"x"}', parent=True, floor=True, require_obstacles=True),
                      target._verdict_key('r1', '{"asset_id":"x"}', parent=True, floor=False, require_obstacles=False)):
            self.assertNotEqual(k, other)
        self.assertEqual(k, target._verdict_key('r1', '{"asset_id":"x"}', parent=True, floor=False, require_obstacles=True))

    def test_record_and_load_union(self):
        f = self.root / 'memo' / 'x.json'
        self.assertEqual(target._load_verdicts(f), set())
        target._record_verdicts(f, {'a', 'b'})
        target._record_verdicts(f, {'b', 'c'})
        self.assertEqual(target._load_verdicts(f), {'a', 'b', 'c'})
        self.assertEqual(json.loads(f.read_text())['schema'], target.CLOSURE_MEMO_SCHEMA)
        f.write_text('{broken')
        self.assertEqual(target._load_verdicts(f), set())
        f.write_text(json.dumps({'schema': 'other', 'verdicts': ['z']}))
        self.assertEqual(target._load_verdicts(f), set())

    def test_concurrent_writers_lose_nothing(self):
        f = self.root / 'memo' / 'x.json'
        threads = [threading.Thread(target=target._record_verdicts, args=(f, {'k%d' % i})) for i in range(20)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(target._load_verdicts(f), {'k%d' % i for i in range(20)})


def _write(path, value):
    path.write_text(json.dumps(value))
    import hashlib
    return {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


class ParseDedupeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_surface_load_same_result_and_reuses_parse(self):
        a = _write(self.root / 'a.json', {'schema': 'rhg.layout_surface_feedback.v1',
                                          'records': {'k1': {'identity': {'i': 1}, 'v': 1}}})
        b = _write(self.root / 'b.json', {'schema': 'rhg.layout_surface_feedback.v1',
                                          'records': {'k2': {'identity': {'i': 2}, 'v': 2}}})
        plain = layout_surface_feedback.load({'support_surface_feedback': [a, b]})
        cache = {}
        first = layout_surface_feedback.load({'support_surface_feedback': [a]}, parsed_cache=cache)
        self.assertEqual(first, layout_surface_feedback.load({'support_surface_feedback': [a]}))
        real = json.loads
        calls = []
        with patch('json.loads', side_effect=lambda s, *x, **k: calls.append(1) or real(s, *x, **k)):
            second = layout_surface_feedback.load({'support_surface_feedback': [a, b]}, parsed_cache=cache)
        self.assertEqual(second, plain)
        self.assertEqual(len(calls), 1)  # only b.json parsed

    def test_floor_load_same_result_with_cache(self):
        producer = floor_body_geometry.HashMemo().digest(
            Path(floor_body_geometry.__file__).with_name('probe_floor_body_geometry.py'))
        src = _write(self.root / 's.json', {'schema': 'rhg.floor_body_meshes.v1', 'producer_sha256': producer,
                                            'records': {'k1': {'identity': {'i': 1}, 'triangles_xyz_m': []}}})
        index = _write(self.root / 'index.json', {'schema': 'rhg.floor_body_mesh_index.v1', 'sources': [src]})
        cache = {}
        self.assertEqual(floor_body_geometry.load(index, parsed_cache=cache), floor_body_geometry.load(index))
        self.assertEqual(floor_body_geometry.load(index, parsed_cache=cache), floor_body_geometry.load(index))
        self.assertTrue(cache)


if __name__ == '__main__':
    unittest.main()
