import inspect
import unittest

import envelope_layout as el
import functional_layout as functional
import joint_layout as joint
import task_scene_setup


def _plan(*, windows=()):
    return {
        'wall_thickness_m': 0.2,
        'wall_height_m': 2.8,
        'rooms': [{'room_id': 'r', 'bounds_m': [0.0, 0.0, 5.09, 5.93]}],
        'doors': [],
        'windows': list(windows),
    }


def _entity(entity_id, role, **extra):
    result = dict(entity_id=entity_id, room_id='r', category=role, role=role,
                  center_xy_m=[2.0, 2.0], yaw_deg=0.0, dimensions_m=[1.0, 1.0, 1.0])
    result.update(extra)
    return result


def _candidate(role, dims, axis='+Y', asset_id='asset'):
    return dict(asset_id=asset_id, normalized_category=role, category=role,
                dimensions_m=list(dims), canonical_front_axis=axis)


class EnvelopeNativeSizeRetry029Test(unittest.TestCase):
    def test_oversized_selected_asset_gets_a_native_envelope_retry(self):
        entity = _entity('sofa', 'sofa')
        candidate = _candidate('sofa', [2.8737, 2.0042, 0.9353], axis='-Y')
        report = el.apply_to_entities(
            [entity], _plan(), candidates_by_entity={'sofa': [candidate]})

        self.assertIn('sofa', report['applied'])
        self.assertGreaterEqual(entity['_envelope_m'][0], 2.8737)
        self.assertGreaterEqual(entity['_envelope_m'][1], 2.0042)
        self.assertNotIn('envelope_size_skipped', report)


class EnvelopeBudget029Test(unittest.TestCase):
    def test_scene_setup_uses_the_joint_default_envelope_budget(self):
        source = inspect.getsource(task_scene_setup)
        self.assertIn("envelope_node_budget=int(os.environ.get('RHG_ENVELOPE_NODE_BUDGET', 2000))", source)


class WindowKeepout029Test(unittest.TestCase):
    def test_tall_bookcase_within_inner_wall_keepout_is_rejected(self):
        window = dict(window_id='w', room_id='r', wall_orientation='V', wall_line_m=0.0,
                      side='W', window_interval_m=[1.0, 4.0],
                      sill_height_m=0.9, head_height_m=2.4)
        pose = _entity('bookcase', 'cabinet', center_xy_m=[0.699, 2.2],
                       yaw_deg=90.0, wall_anchor='W',
                       dimensions_m=[1.6, 0.4238, 2.0],
                       _inner=[0.105, 0.105, 4.985, 5.825],
                       _access=None, base_z_m=0.0,
                       layout_relation='window_sill_overlap_m=0.1')

        errors = joint.placement_errors(pose, {}, _plan(windows=[window]), [])

        self.assertIn('retained_window', {error['reason'] for error in errors})

    def test_low_counter_at_the_same_window_remains_legal(self):
        window = dict(window_id='w', room_id='r', wall_orientation='V', wall_line_m=0.0,
                      side='W', window_interval_m=[1.0, 4.0],
                      sill_height_m=0.9, head_height_m=2.4)
        pose = _entity('counter', 'cabinet', center_xy_m=[0.3, 2.2],
                       yaw_deg=90.0, wall_anchor='W',
                       dimensions_m=[0.65, 0.6, 0.95],
                       _inner=[0.105, 0.105, 4.985, 5.825],
                       _access=None, base_z_m=0.0,
                       layout_relation='window_sill_overlap_m=0.1')

        errors = joint.placement_errors(pose, {}, _plan(windows=[window]), [])

        self.assertNotIn('retained_window', {error['reason'] for error in errors})


class PairGap029Test(unittest.TestCase):
    @unittest.skip('029 item 4 (visual-footprint pair gap) deferred to the next round')
    def test_coffee_table_gap_uses_sofa_visual_footprint(self):
        sofa = _entity(
            'sofa', 'sofa', center_xy_m=[0.0, 0.0], yaw_deg=0.0,
            dimensions_m=[2.8737, 2.0042, 0.9353],
            source_visual_footprint_polygon_xy_m=[
                [-1.44, -1.00], [1.44, -1.00], [1.44, 0.90], [-1.44, 0.90]
            ], canonical_front_axis='-Y')
        coffee = _entity(
            'coffee_table', 'coffee_table', center_xy_m=[0.0, -1.75], yaw_deg=0.0,
            dimensions_m=[1.6, 0.8, 0.46], canonical_front_axis='+Y')
        relation = {'kind': 'in_front_of', 'subject': 'coffee_table', 'object': 'sofa'}

        self.assertTrue(functional.relation_failure(
            relation, coffee, sofa, {'sofa': sofa, 'coffee_table': coffee},
            joint.bounds, joint.front_vector))

    def test_straight_sofa_with_a_quarter_metre_gap_remains_legal(self):
        sofa = _entity(
            'sofa', 'sofa', center_xy_m=[0.0, 0.0], yaw_deg=0.0,
            dimensions_m=[2.0, 1.0, 0.9],
            source_visual_footprint_polygon_xy_m=[
                [-1.0, -0.5], [1.0, -0.5], [1.0, 0.5], [-1.0, 0.5]
            ], canonical_front_axis='-Y')
        coffee = _entity(
            'coffee_table', 'coffee_table', center_xy_m=[0.0, -1.35], yaw_deg=0.0,
            dimensions_m=[1.0, 0.6, 0.46], canonical_front_axis='+Y')
        relation = {'kind': 'in_front_of', 'subject': 'coffee_table', 'object': 'sofa'}

        self.assertFalse(functional.relation_failure(
            relation, coffee, sofa, {'sofa': sofa, 'coffee_table': coffee},
            joint.bounds, joint.front_vector))


if __name__ == '__main__':
    unittest.main()


class BlenderImportSafety032Test(unittest.TestCase):
    def test_window_keepout_constant_matches_rules_yaml(self):
        import layout_rules
        self.assertAlmostEqual(joint.WINDOW_TALL_KEEPOUT_M, layout_rules.load('current').c('WINDOW_TALL_KEEPOUT_M'))

    def test_joint_layout_imports_without_yaml(self):
        # Blender's Python has no PyYAML; joint_layout is imported by the saved-geometry audit there.
        import subprocess, sys, os, textwrap
        code = textwrap.dedent('''
            import sys, builtins
            real = builtins.__import__
            def guard(name, *a, **k):
                if name == 'yaml' or name.startswith('yaml.'):
                    raise ModuleNotFoundError("No module named 'yaml'")
                return real(name, *a, **k)
            builtins.__import__ = guard
            import joint_layout
            print('ok')
        ''')
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
        out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])


class CompactKitchenPlanIdentity034Test(unittest.TestCase):
    def test_compact_kitchen_hint_is_set_after_plan_fingerprint(self):
        # A recovery attempt with compact_kitchen must not change the frozen-plan fingerprint the window readback binds to.
        import inspect
        source = inspect.getsource(joint.solve)
        self.assertLess(source.index('original_plan_sha256=fingerprint(plan)'), source.index("plan['_compact_kitchen']"))
