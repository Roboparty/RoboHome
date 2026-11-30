"""Task 015: preserve normal projections and audit topology recovery."""
import copy
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch


SCRIPT = ((Path(__file__).resolve().parents[1] / 'src') /
          'engine/source/scripts/prepare_cabinet_layout_evidence.py')
spec = importlib.util.spec_from_file_location('cabinet_evidence_015', SCRIPT)
target = importlib.util.module_from_spec(spec)
spec.loader.exec_module(target)

try:
    import shapely
except ModuleNotFoundError as error:
    if error.name != 'shapely':
        raise
    shapely = None
else:
    from shapely.geometry import MultiPoint
    from shapely.ops import unary_union
    try:
        from shapely.errors import GEOSException
    except ImportError:  # Shapely 1.x.
        from shapely.errors import TopologicalError as GEOSException


PARTS = [
    [[0., 0.], [2., 0.], [2., 1.], [0., 1.]],
    [[1., .5], [3., .5], [3., 2.], [1., 2.]],
]


class ProjectionHelperContractTests(unittest.TestCase):
    def test_helper_is_available_without_importing_shapely(self):
        self.assertTrue(callable(getattr(target, '_robust_projection_union', None)))


@unittest.skipIf(shapely is None, 'Shapely is not installed in this Python environment')
class ObstacleUnionTests(unittest.TestCase):
    def robust_union(self, parts):
        helper = getattr(target, '_robust_projection_union', None)
        self.assertTrue(callable(helper), 'robust projection union helper is required')
        return helper(parts)

    def fail_unions(self, count):
        """Inject topology failures, then use the real GEOS union."""
        original = GEOSException('TopologyException: side location conflict')
        remaining = [count]

        def union(geometries):
            if remaining[0]:
                error = (original if remaining[0] == count else
                         GEOSException('TopologyException: later union failure'))
                remaining[0] -= 1
                raise error
            return unary_union(geometries)

        return patch('shapely.ops.unary_union', side_effect=union), original

    def assert_positive(self, geometry):
        self.assertFalse(geometry.is_empty)
        self.assertGreater(geometry.area, 0)

    def test_normal_union_is_byte_identical(self):
        # Include disconnected and lower-dimensional components: no cleanup is
        # allowed on the successful fast path, even when parts are degenerate.
        for parts in (PARTS, PARTS + [[[7., 7.]], [[8., 8.], [9., 9.]]],
                      [PARTS[0], [[4., 0.], [5., 0.], [4., 1.]]]):
            with self.subTest(parts=parts):
                before = copy.deepcopy(parts)
                expected = unary_union([MultiPoint(p).convex_hull for p in parts])
                actual, fallback = self.robust_union(parts)
                self.assertEqual(actual.wkb_hex, expected.wkb_hex)
                self.assertEqual(actual.area, expected.area)
                self.assertIsNone(fallback)
                self.assertEqual(parts, before)

    def test_first_failure_repairs_and_discards_degenerate_hulls(self):
        parts = PARTS + [[], [[7., 7.], [7., 7.]], [[8., 8.], [9., 9.]]]
        failure, _ = self.fail_unions(1)
        with failure:
            geometry, fallback = self.robust_union(parts)
        self.assertEqual(fallback, 'make_valid')
        self.assert_positive(geometry)
        self.assertTrue(geometry.equals(unary_union([MultiPoint(p).convex_hull for p in PARTS])))
        self.assertEqual(geometry.geom_type, 'Polygon')

    def test_second_failure_snaps_to_one_micrometre_grid(self):
        if not hasattr(shapely, 'set_precision'):
            self.skipTest('Shapely set_precision is unavailable')
        parts = [[[x + .0000004, y + .0000004] for x, y in p] for p in PARTS]
        expected = unary_union([shapely.set_precision(MultiPoint(p).convex_hull, 1e-6)
                                for p in parts])
        failure, _ = self.fail_unions(2)
        with failure:
            geometry, fallback = self.robust_union(parts)
        self.assertEqual(fallback, 'set_precision')
        self.assertEqual(geometry.wkb_hex, expected.wkb_hex)
        self.assert_positive(geometry)

    def test_all_union_failures_use_global_hull(self):
        failure, _ = self.fail_unions(3)
        with failure:
            geometry, fallback = self.robust_union(PARTS)
        expected = MultiPoint([point for part in PARTS for point in part]).convex_hull
        self.assertEqual(fallback, 'global_hull')
        self.assertEqual(geometry.wkb_hex, expected.wkb_hex)
        for part in PARTS:
            self.assertTrue(geometry.covers(MultiPoint(part)))

    def test_missing_optional_functions_use_buffer_zero(self):
        # Remove attributes, as on older Shapely releases, rather than merely
        # replacing their return values with mocks.
        with patch.dict(shapely.__dict__):
            shapely.__dict__.pop('make_valid', None)
            shapely.__dict__.pop('set_precision', None)
            for count, expected_fallback in ((1, 'make_valid'), (2, 'set_precision')):
                with self.subTest(failures=count):
                    failure, _ = self.fail_unions(count)
                    with failure:
                        geometry, fallback = self.robust_union(PARTS)
                    expected = unary_union([MultiPoint(p).convex_hull.buffer(0) for p in PARTS])
                    self.assertEqual(geometry.wkb_hex, expected.wkb_hex)
                    self.assertEqual(fallback, expected_fallback)

    def test_repair_operation_failure_continues_to_next_stage(self):
        failure, _ = self.fail_unions(1)
        with failure, patch.object(shapely, 'make_valid', create=True,
                                   side_effect=GEOSException('repair failed')):
            geometry, fallback = self.robust_union(PARTS)
        self.assertEqual(fallback, 'set_precision')
        self.assert_positive(geometry)

    def test_precision_operation_failure_continues_to_global_hull(self):
        failure, _ = self.fail_unions(2)
        with failure, patch.object(shapely, 'set_precision', create=True,
                                   side_effect=GEOSException('precision failed')):
            geometry, fallback = self.robust_union(PARTS)
        self.assertEqual(fallback, 'global_hull')
        self.assert_positive(geometry)

    def test_degenerate_parts_preserve_successful_original_result(self):
        for parts in ([[[0., 0.], [1., 1.], [2., 2.]]],
                      [[[1., 1.], [1., 1.], [1., 1.]]], [[], []]):
            with self.subTest(parts=parts):
                geometry, fallback = self.robust_union(parts)
                expected = unary_union([MultiPoint(p).convex_hull for p in parts])
                self.assertEqual(geometry.wkb_hex, expected.wkb_hex)
                self.assertIsNone(fallback)

    def test_zero_area_repairs_can_recover_with_global_hull(self):
        parts = [[[0., 0.], [1., 0.]], [[0., 1.], [1., 1.]]]
        failure, _ = self.fail_unions(1)
        with failure:
            geometry, fallback = self.robust_union(parts)
        self.assertEqual(fallback, 'global_hull')
        self.assertEqual(geometry.area, 1.)

    def test_empty_or_zero_area_fallback_reraises_original_exception(self):
        for parts in ([], [[], []], [[[0., 0.], [1., 1.], [2., 2.]]],
                      [[[1., 1.], [1., 1.]]]):
            for failures in (1, 3):
                with self.subTest(parts=parts, failures=failures):
                    failure, original = self.fail_unions(failures)
                    with failure, self.assertRaises(GEOSException) as caught:
                        self.robust_union(parts)
                    self.assertIs(caught.exception, original)

    def test_non_geos_exception_propagates_without_fallback(self):
        original = ValueError('bad input')
        with patch('shapely.ops.unary_union', side_effect=original) as union:
            with self.assertRaises(ValueError) as caught:
                self.robust_union(PARTS)
        self.assertIs(caught.exception, original)
        self.assertEqual(union.call_count, 1)

    def compile_record(self, parts):
        """Run the real evidence writer; substitute only Blender probes."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pool, config, out = root/'pool.sqlite', root/'config.json', root/'out'
            candidate = dict(pool_candidate_key='cabinet', asset_id='cabinet',
                             dimensions_m=[2., 1., 1.])
            with sqlite3.connect(str(pool)) as db:
                db.execute('CREATE TABLE candidates (candidate_key TEXT, candidate_json TEXT)')
                db.execute('INSERT INTO candidates VALUES (?, ?)',
                           ('cabinet', json.dumps(candidate)))
            target.write(pool.with_suffix('.receipt.json'), dict(sha256=target.sha(pool)))
            target.write(root/'surfaces.json', dict(schema='rhg.prepared_support_surfaces.v1', sources=[]))
            target.write(root/'floor.json', dict(sources=[], support_obstacle_sources=[]))
            target.write(config, dict(blender='mock-blender',
                prepared_support_surfaces=str(root/'surfaces.json'),
                prepared_floor_body_geometry=str(root/'floor.json')))
            original_record = dict(projection_parts_xy_m=parts, asset_id='cabinet')

            def probe(command, **kwargs):
                output = Path(command[command.index('--out') + 1])
                records = {
                    'floor.json': {'cabinet': {}},
                    'surfaces.json': {'cabinet': dict(upward_planes=[dict(area_m2=2., height_m=1.)])},
                    'obstacle_parts.json': {'cabinet': original_record},
                }
                target.write(output, dict(records=records[output.name], failures=[]))

            argv = [str(SCRIPT), '--pool', str(pool), '--config', str(config), '--out', str(out)]
            with patch.object(sys, 'argv', argv), \
                    patch.object(target.subprocess, 'run', side_effect=probe), \
                    redirect_stdout(io.StringIO()):
                target.main()
            return target.read(out/'obstacles.json')['records']['cabinet']

    def test_normal_evidence_record_is_unchanged(self):
        geometry = unary_union([MultiPoint(p).convex_hull for p in PARTS])
        self.assertEqual(self.compile_record(PARTS), dict(asset_id='cabinet',
            projection_wkb_hex=geometry.wkb_hex, projection_area_m2=geometry.area,
            convexified_across_parts=False))

    def test_evidence_records_successful_fallback_stage(self):
        for failures, expected in ((1, 'make_valid'), (2, 'set_precision'), (3, 'global_hull')):
            with self.subTest(fallback=expected):
                failure, _ = self.fail_unions(failures)
                with failure:
                    record = self.compile_record(PARTS)
                self.assertEqual(record['projection_union_fallback'], expected)
                self.assertGreater(record['projection_area_m2'], 0)
                self.assertEqual(record['convexified_across_parts'], expected == 'global_hull')


if __name__ == '__main__':
    unittest.main()
