import unittest
from unittest.mock import patch

from engine.real_test import render_wholehouse as renderer


class RenderExitContractTests(unittest.TestCase):
    def test_completed_render_with_occluded_targets_is_auditable(self):
        result = {'passed': False, 'render_completed': True, 'source_unchanged': True}
        with patch.object(renderer, 'parse_args'), patch.object(renderer, 'run', return_value=result):
            self.assertEqual(renderer.main([]), 0)

    def test_interrupted_render_still_exits_nonzero(self):
        result = {'passed': False, 'render_completed': False, 'source_unchanged': True}
        with patch.object(renderer, 'parse_args'), patch.object(renderer, 'run', return_value=result):
            self.assertEqual(renderer.main([]), 1)

    def test_source_mutation_is_never_successful_execution(self):
        result = {'passed': False, 'render_completed': True, 'source_unchanged': False}
        with patch.object(renderer, 'parse_args'), patch.object(renderer, 'run', return_value=result):
            self.assertEqual(renderer.main([]), 1)
