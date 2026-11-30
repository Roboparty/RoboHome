"""Digest-cache opt-in survives real scene-generation environment boundaries."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = (Path(__file__).resolve().parents[1] / 'src')
NATIVE = ROOT / 'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0] = [str(ROOT), str(NATIVE), str(ROOT / 'engine')]

import build_native_shell_case as shell
import native_asset_activation
import stable_pipeline
from real_test import run_three_houses
from tools.rplan import shell_check


KEY = 'RHG_DIGEST_CACHE'
CHILD = "import json, os; print(json.dumps({k: os.environ[k] for k in ['RHG_DIGEST_CACHE'] if k in os.environ}))"


class PersistentDigestEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='rhg-digest-env-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.config = dict(threads=1, gpu='', library_root=str(self.root / 'library'),
            mdl_search_paths=[], cache_root=str(self.root / 'cache'),
            rplan_seeds=str(self.root / 'rplan.json'), seed=1)

    def environments(self):
        for value in (str(self.root / 'digest cache'), None, ''):
            environment = {'PATH': os.defpath, 'RHG_UNRELATED': 'discard'}
            if value is not None:
                environment[KEY] = value
            yield value, environment

    def assert_cache(self, environment, expected):
        actual = {KEY: environment[KEY]} if KEY in environment else {}
        self.assertEqual(actual, {} if expected is None else {KEY: expected})

    def actual_child(self, environment):
        result = subprocess.run([sys.executable, '-B', '-c', CHILD],
            env=environment, capture_output=True, text=True, check=True, timeout=10)
        return json.loads(result.stdout)

    def test_stable_pipeline_retains_present_missing_and_empty_value(self):
        for value, parent in self.environments():
            with self.subTest(value=value), patch.dict(os.environ, parent, clear=True):
                child = stable_pipeline.child_environment(self.config, self.root / 'output')
                self.assert_cache(child, value)
                self.assertNotIn('RHG_UNRELATED', child)
                self.assert_cache(self.actual_child(child), value)

    def test_case_filter_and_stable_pipeline_preserve_opt_in(self):
        for value, parent in self.environments():
            for native in (False, True):
                with self.subTest(value=value, native=native), patch.dict(os.environ, parent, clear=True):
                    case = run_three_houses.case_environment(self.root / 'case', native=native)
                    self.assert_cache(case, value)
                    self.assertNotIn('RHG_UNRELATED', case)
                    with run_three_houses.environment_scope(case):
                        child = stable_pipeline.child_environment(self.config, self.root / 'output')
                    self.assert_cache(self.actual_child(child), value)

    def test_native_activation_child_inherits_present_missing_and_empty_value(self):
        for value, parent in self.environments():
            with self.subTest(value=value), patch.dict(os.environ, parent, clear=True):
                log = self.root / 'activation.log'
                native_asset_activation._run([sys.executable, '-B', '-c', CHILD], log, 10)
                self.assert_cache(json.loads(log.read_text()), value)

    def test_rplan_shell_check_preserves_opt_in_with_rebuilt_driver_environment(self):
        execute = subprocess.run
        driver = SimpleNamespace(environment=lambda tree, case: {},
            load=lambda config: {'rootfs': str(self.root / 'rootfs')},
            CONFIG='fixture-config', BLENDER='fixture-blender')

        def native_child(command, **kwargs):
            self.assertIn('build-shell', command)
            return execute([sys.executable, '-B', '-c', CHILD], **kwargs)

        for value, parent in self.environments():
            with self.subTest(value=value), patch.dict(os.environ, parent, clear=True), \
                    patch.object(shell_check.subprocess, 'run', side_effect=native_child):
                result = shell_check.build_one((driver, self.root, {'plan_id': 'fixture'},
                    self.root, 'test', True))
                self.assertEqual(result['returncode'], 0)
                self.assert_cache(json.loads(result['tail']), value)

    def test_native_shell_filter_preserves_opt_in_before_native_import(self):
        plan = {'rooms': [
            {'room_id': 'bedroom', 'room_type': 'bedroom', 'bounds_m': [0, 0, 3, 3]},
            {'room_id': 'living', 'room_type': 'living_room', 'bounds_m': [3, 0, 6, 3]},
        ]}
        for index, (value, parent) in enumerate(self.environments()):
            engine = self.root / ('engine_' + str(index))
            args = argparse.Namespace(engine=engine, case=engine / 'case', prompt_file=None,
                description='', floorplan_image=None, seed=1, rootfs=None)
            captured = {}

            def stop_before_native_import(name):
                self.assertEqual(name, 'rhg_task_contract_generate_v16_1p_procedural_pure')
                captured.update(os.environ)
                raise RuntimeError('stop before optional native dependencies')

            with self.subTest(value=value), patch.dict(os.environ, parent, clear=True), \
                    patch.object(sys, 'path', list(sys.path)), \
                    patch.object(shell, 'DEFAULT_ENGINE', engine), \
                    patch.object(shell, 'select_rplan', return_value=(plan, {})), \
                    patch.object(shell.importlib, 'import_module', side_effect=stop_before_native_import):
                result = shell.prepare(args)
                self.assertIn('stop before optional native dependencies', result.get('error', ''))
                self.assert_cache(captured, value)
                self.assertNotIn('RHG_UNRELATED', captured)
                self.assert_cache(self.actual_child(captured), value)


if __name__ == '__main__':
    unittest.main()
