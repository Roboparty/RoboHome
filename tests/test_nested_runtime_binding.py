import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from prepare_task_runtime import bind_domains, _native


class ReachedNative(Exception):
    pass


class NestedRuntimeBindingTests(unittest.TestCase):
    def test_repeated_nested_recovery_keeps_the_same_native_engine(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = Path(directory).resolve()/'engine'
            marker = engine/'source/scripts/prepare_asset_pool.py'
            marker.parent.mkdir(parents=True)
            marker.write_text('')
            for relative in ['runs/case/declared_layout',
                             'runs/case/layout_recovery/attempt_002/declared_layout',
                             'runs/case/layout_recovery/attempt_003/declared_layout']:
                runtime = dict(baseline_root=str(engine/relative))
                with self.subTest(relative=relative), patch('prepare_task_runtime._native',
                        side_effect=ReachedNative) as native:
                    with self.assertRaises(ReachedNative):
                        bind_domains(runtime, {})
                    native.assert_called_once_with(engine)

    def test_explicit_native_source_root_controls_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = Path(directory).resolve()/'engine'
            marker = engine/'source/scripts/prepare_asset_pool.py'
            marker.parent.mkdir(parents=True)
            marker.write_text('')
            runtime = dict(baseline_root=str(Path(directory)/'portable/case/layout'),
                           native_source_root=str(engine/'source'))
            with patch('prepare_task_runtime._native', side_effect=ReachedNative) as native:
                with self.assertRaises(ReachedNative):
                    bind_domains(runtime, {})
                native.assert_called_once_with(engine)

    def test_other_cached_engine_is_still_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = Path(directory).resolve()/'engine'
            cached = SimpleNamespace(__file__=str(Path(directory)/'other/runtime_configuration.py'))
            with patch.dict(sys.modules, runtime_configuration=cached), patch.object(sys, 'path', list(sys.path)):
                with self.assertRaisesRegex(RuntimeError, 'another engine'):
                    _native(engine)


if __name__ == '__main__':
    unittest.main()
