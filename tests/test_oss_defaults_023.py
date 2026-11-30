"""Task 023: entrypoint defaults, inherited environments and curated seeds."""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import scene_workflow

ROOT = (Path(__file__).resolve().parents[1] / 'src')
CHILD_EXPECTED = {
    'RHG_ROOM_SEARCH_BUDGETS': '{"bath":{"max_nodes_per_room":20000}}',
    'RHG_FLOOR_COVER_COLLISION_OMISSION': '1',
    'RHG_RECOVERY_MAX_ATTEMPTS': '20',
    'RHG_PENETRATION_TOLERANCE_M': '0.001',
    'RHG_COMPACT_KITCHEN': '1',
}
EXPECTED = {
    **CHILD_EXPECTED,
    'RHG_ENVELOPE_LAYOUT': '1',
    'RHG_LAYOUT_RULES': 'proposed',
    'RHG_DOOR_LEAF_FALLBACK_POLICY': 'open_internal_v1',
    'RHG_RECOVERY_SEARCH_BUDGET_POLICY': 'shared_recovery_budget_v1',
    'RHG_LAYOUT_RECOVERY_POLICY': 'stable_group_v1',
    'RHG_SUPPORT_COLLISION_OMISSION_POLICY': 'decorative_lamp_v1',
    'RHG_EARLY_OMISSION_MIN_ATTEMPTS': '2',
    'RHG_RECOVERY_SOLVE_CAP_S': '240',
}
KEYS = (*CHILD_EXPECTED, 'RHG_DIGEST_CACHE')


class OSSDefaultsTests(unittest.TestCase):
    def dispatch(self, stage, environment):
        with patch.dict(os.environ, environment, clear=True), \
                patch.object(sys, 'argv', ['scene_workflow.py', stage, '--case', 'test-output/oss-case']), \
                patch.object(scene_workflow.subprocess, 'run') as run:
            run.return_value.returncode = 0
            self.assertEqual(scene_workflow.main(), 0)
            return run.call_args.kwargs['env']

    def test_defaults_reach_build_prepare_execute_children_without_creating_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            for stage in ('build-shell', 'prepare', 'execute'):
                with self.subTest(stage=stage):
                    cache = Path(folder) / stage / 'robohomegen/digest'
                    env = self.dispatch(stage, {'XDG_CACHE_HOME': str(Path(folder) / stage)})
                    for key, value in EXPECTED.items():
                        self.assertEqual(env.get(key), value, key)
                    self.assertEqual(env.get('RHG_DIGEST_CACHE'), str(cache))
                    self.assertFalse(cache.exists())

    def test_unset_or_empty_xdg_uses_home_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            for extra in ({}, {'XDG_CACHE_HOME': ''}):
                env = self.dispatch('prepare', {'HOME': folder, **extra})
                cache = Path(folder) / '.cache/robohomegen/digest'
                self.assertEqual(env.get('RHG_DIGEST_CACHE'), str(cache))
                self.assertFalse(cache.exists())

    def test_user_overrides_win_including_empty_off_switches(self):
        with tempfile.TemporaryDirectory() as folder:
            overrides = dict(zip(KEYS, ('{}', '0', '3', '0', '0', str(Path(folder) / 'custom'))))
            for values in (overrides, dict.fromkeys(KEYS, '')):
                env = self.dispatch('execute', {'HOME': folder, **values})
                self.assertEqual({key: env.get(key) for key in KEYS}, values)
                self.assertFalse((Path(folder) / '.cache').exists())

    def test_legacy_sets_nothing_and_keeps_explicit_values(self):
        with tempfile.TemporaryDirectory() as folder:
            for values in ({}, {'RHG_COMPACT_KITCHEN': '1', 'RHG_DIGEST_CACHE': ''}):
                env = self.dispatch('build-shell', {'HOME': folder, 'RHG_LEGACY_DEFAULTS': '1', **values})
                self.assertEqual({key: env[key] for key in KEYS if key in env}, values)
                self.assertFalse((Path(folder) / '.cache').exists())

    def test_real_child_process_inherits_all_six_values(self):
        with tempfile.TemporaryDirectory() as folder:
            child = Path(folder) / 'inspect_env.py'
            receipt = Path(folder) / 'environment.json'
            child.write_text('import json, os\nfrom pathlib import Path\n'
                             + 'Path(' + repr(str(receipt)) + ').write_text(json.dumps(dict(os.environ)))\n')
            for stage in ('build-shell', 'prepare', 'execute'):
                with self.subTest(stage=stage), \
                        patch.dict(os.environ, {'HOME': folder}, clear=True), \
                        patch.object(scene_workflow, 'SHELL_BUILDER', child), \
                        patch.object(scene_workflow, 'TASK_PIPELINE', child), \
                        patch.object(sys, 'argv', ['scene_workflow.py', stage]):
                    self.assertEqual(scene_workflow.main(), 0)
                    env = json.loads(receipt.read_text())
                    for key, value in EXPECTED.items():
                        self.assertEqual(env.get(key), value, key)
                    self.assertEqual(env.get('RHG_DIGEST_CACHE'),
                                     str(Path(folder) / '.cache/robohomegen/digest'))

    def test_shell_filter_preserves_recommendations_and_overrides(self):
        import build_native_shell_case as shell
        plan = {'rooms': [
            {'room_id': 'master', 'room_type': 'master_bedroom', 'bounds_m': [0, 0, 3, 3]},
            {'room_id': 'living', 'room_type': 'living_room', 'bounds_m': [3, 0, 6, 3]},
        ]}
        with tempfile.TemporaryDirectory() as folder:
            for i, values in enumerate(({**CHILD_EXPECTED, 'RHG_DIGEST_CACHE': ''}, dict.fromkeys(KEYS, ''))):
                engine = Path(folder) / str(i)
                args = SimpleNamespace(engine=engine, case=engine / 'case', prompt_file=None,
                    description='', floorplan_image=None, seed=23, rootfs=None)
                captured = {}

                def capture(name):
                    captured.update(os.environ)
                    raise RuntimeError('captured before optional native imports')

                with self.subTest(values=values), \
                        patch.dict(os.environ, {**values, 'RHG_UNRELATED': 'discard'}, clear=True), \
                        patch.object(sys, 'path', sys.path.copy()), \
                        patch.object(shell, 'DEFAULT_ENGINE', engine), \
                        patch.object(shell, 'select_rplan', return_value=(plan, {})), \
                        patch.object(shell.importlib, 'import_module', side_effect=capture):
                    result = shell.prepare(args)
                    self.assertIn('captured before optional native imports', result.get('error', ''))
                self.assertEqual({key: captured.get(key) for key in KEYS}, values)
                self.assertNotIn('RHG_UNRELATED', captured)

    def test_case_environment_preserves_recommended_values(self):
        from engine.real_test.run_three_houses import case_environment
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {**CHILD_EXPECTED, 'RHG_DIGEST_CACHE': ''}, clear=True):
            env = case_environment(folder)
            for key, value in {**CHILD_EXPECTED, 'RHG_DIGEST_CACHE': ''}.items():
                self.assertEqual(env.get(key), value, key)


class CuratedLibraryTests(unittest.TestCase):
    @unittest.skipUnless((ROOT / 'engine/source/configs/floorplans/rplan_production_25.json').is_file(),
                         'RPLAN-derived libraries are not bundled (private data)')
    def test_only_failed_indices_are_removed_and_other_data_is_preserved(self):
        folder = ROOT / 'engine/source/configs/floorplans'
        old = json.loads((folder / 'rplan_production_25.json').read_text())
        new = json.loads((folder / 'rplan_production_16.json').read_text())
        removed = [0, 1, 2, 3, 4, 5, 15, 20]
        self.assertEqual(new['plan_count'], 16)
        self.assertEqual(new['plans'], [p for i, p in enumerate(old['plans']) if i not in removed])
        for key in old.keys() - {'plans', 'plan_count', 'provenance'}:
            self.assertEqual(new[key], old[key])
        for key, value in old['provenance'].items():
            self.assertEqual(new['provenance'][key], value)
        note = new['provenance']['oss_curation_023']
        self.assertEqual(note['removed_plan_indices'], removed)
        self.assertIn('Ordinary openings require a one-metre declared interval', note['reason'])
        self.assertIn('authored window not in legal exterior interval', note['reason'])
        self.assertEqual(note['known_window_failure_index'], 5)

    def test_curated_library_matches_two_bedrooms_and_rejects_three(self):
        from scene_input import select_rplan
        from scene_input import DEFAULT_FLOORPLAN_LIBRARY as library
        plan, _ = select_rplan(library, '两室住宅', seed=23)
        self.assertEqual(sum('bedroom' in room['room_type'] for room in plan['rooms']), 2)
        with self.assertRaises(ValueError):
            select_rplan(library, '三室住宅', seed=23)


if __name__ == '__main__':
    unittest.main()
