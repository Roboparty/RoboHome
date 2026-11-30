import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import scene_workflow


class SceneWorkflowTests(unittest.TestCase):
    def setUp(self):
        # CLI defaults are process-wide; preserve the caller's environment in tests.
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)

    def run_stage(self, argv):
        with patch.object(sys, 'argv', ['scene_workflow.py', *argv]), \
                patch.object(scene_workflow.subprocess, 'run') as run:
            run.return_value.returncode = 0
            result = scene_workflow.main()
        self.assertEqual(result, 0)
        return run.call_args.args[0]

    def test_build_shell_forwards_to_builder_with_execute_enabled(self):
        command = self.run_stage(['build-shell', '--case', 'test-output/new-case'])
        self.assertEqual(command[1:3], ['-B', str(scene_workflow.SHELL_BUILDER)])
        self.assertEqual(command[3:], ['--execute', '--case', 'test-output/new-case'])

    def test_prepare_and_execute_forward_to_task_pipeline(self):
        for stage in ('prepare', 'execute', 'audit'):
            with self.subTest(stage=stage):
                command = self.run_stage([stage, '--case', 'test-output/new-case'])
                self.assertEqual(command[1:3], ['-B', str(scene_workflow.TASK_PIPELINE)])
                self.assertEqual(command[3:], [stage, '--case', 'test-output/new-case'])

    def test_stage_exit_code_is_propagated(self):
        with patch.object(sys, 'argv', ['scene_workflow.py', 'execute']), \
                patch.object(scene_workflow.subprocess, 'run') as run:
            run.return_value.returncode = 17
            self.assertEqual(scene_workflow.main(), 17)

    def test_stage_help_is_forwarded_to_the_underlying_command(self):
        command = self.run_stage(['prepare', '--help'])
        self.assertEqual(command[-1], '--help')

    def test_connection_revision_forwards_paths_without_shell_interpolation(self):
        command = self.run_stage(['revise-connections', '--scene', 'test-output/saved house', '--output', 'test-output/revised house'])
        self.assertEqual(command[1:3], ['-B', str(scene_workflow.ROOT / 'run_connection_revision.py')])
        self.assertEqual(command[3:], ['--scene', 'test-output/saved house', '--output', 'test-output/revised house'])

    def test_dining_revision_uses_saved_scene_stage(self):
        command = self.run_stage(['place-dining', '--scene', 'test-output/connected', '--output', 'test-output/dining'])
        self.assertEqual(command[1:3], ['-B', str(scene_workflow.ROOT / 'run_dining_wall_revision.py')])
        self.assertEqual(command[3:], ['--scene', 'test-output/connected', '--output', 'test-output/dining'])


if __name__ == '__main__':
    unittest.main()
