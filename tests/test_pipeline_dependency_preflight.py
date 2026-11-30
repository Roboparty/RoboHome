import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import task_scene_pipeline as pipeline


class PreflightTests(unittest.TestCase):
    def test_prepare_reports_missing_runtime_dependencies_before_reading_the_shell(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(pipeline, 'ENGINE', Path(directory)/'engine'):
            with self.assertRaisesRegex(FileNotFoundError, 'Generation package is incomplete'):
                pipeline.prepare(Path(directory)/'case', Path(directory)/'rootfs')

    def test_execute_checks_dependencies_before_starting_a_child(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(pipeline, 'ENGINE', Path(directory)/'engine'):
            with patch('sys.argv', ['task_scene_pipeline.py', 'execute', '--case', directory]):
                with self.assertRaisesRegex(FileNotFoundError, 'Generation package is incomplete'):
                    pipeline.main()


if __name__ == '__main__':
    unittest.main()
