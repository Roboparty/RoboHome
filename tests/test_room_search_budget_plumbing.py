"""Request and retry plumbing for opt-in room search budgets."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import recovery_search_budget as budget
import task_scene_setup as setup


class RoomSearchBudgetPlumbingTests(unittest.TestCase):
    def test_native_request_without_environment_has_no_overrides(self):
        with patch.dict(os.environ, {}, clear=True):
            result = setup.native_request({'task_text': 'test', 'entities': []})
        self.assertNotIn('room_budget_overrides', result['search'])

    def test_native_request_includes_parsed_overrides(self):
        for raw in ('{}', '{"bath": {"max_nodes_per_room": 20000}, '
                    '"living_room": {"max_seconds_per_room": 90.5}}'):
            with self.subTest(raw=raw), patch.dict(os.environ, {'RHG_ROOM_SEARCH_BUDGETS': raw}, clear=True):
                request = {'task_text': 'test', 'entities': []}
                before = copy.deepcopy(request)
                result = setup.native_request(request)
                self.assertEqual(result['search']['room_budget_overrides'], setup.room_search_budgets())
                self.assertEqual(result['search']['room_budget_overrides'], json.loads(raw))
                self.assertEqual(request, before)

    def test_nonfinite_and_wrongly_typed_caps_are_rejected(self):
        for raw in ('{"bath":{"max_seconds_per_room":NaN}}',
                    '{"bath":{"max_seconds_per_room":Infinity}}',
                    '{"bath":{"max_seconds_per_room":true}}',
                    '{"bath":{"max_nodes_per_room":"1"}}'):
            with self.subTest(raw=raw), patch.dict(os.environ, {'RHG_ROOM_SEARCH_BUDGETS': raw}):
                with self.assertRaises(ValueError):
                    setup.room_search_budgets()

    def test_recovery_receipt_and_retry_preserve_overrides(self):
        overrides = {'bath': {'max_nodes_per_room': 20000},
                     'living_room': {'max_seconds_per_room': 90}}
        request = {'search': {'max_seconds_total': 1800, 'room_budget_overrides': overrides}}
        runtime = {'layout_recovery_budget': {'search_policy': budget.POLICY}}
        before = copy.deepcopy(request)
        with patch.dict(os.environ, {}, clear=True):
            receipt = budget.configure(request, runtime)
        before['search']['max_seconds_total'] = request['search']['max_seconds_total']
        self.assertEqual(request, before)
        for key in ('input_search', 'effective_search'):
            self.assertEqual(receipt[key]['room_budget_overrides'], overrides)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            retry = root / 'retry'
            retry.mkdir()
            for case in (root, retry):
                for name, value in (('source_request.json', request), ('request.json', request),
                                    ('runtime.json', runtime)):
                    (case / name).write_text(json.dumps(value))
            (root / 'recovery_search_budget.json').write_text(json.dumps(receipt))
            budget.copy_to_retry(root, retry)
            self.assertEqual(budget.validate(retry), receipt)
            self.assertEqual(json.loads((retry / 'request.json').read_text())['search']['room_budget_overrides'], overrides)

    def test_dynamic_selection_retry_preserves_search(self):
        from test_dynamic_selection import fixture
        from test_dynamic_selection_recovery import SelectionRecoveryTests
        request, spec, _ = fixture()
        request['search'] = {'max_seconds_total': 540, 'room_budget_overrides':
                             {'bath': {'max_nodes_per_room': 20000}}}
        before = copy.deepcopy(request['search'])
        helper = SelectionRecoveryTests()
        state = helper.state(request, spec)
        state['excluded_by_need'] = {'sofa': ['old', 'new']}
        with patch.dict(os.environ, {}, clear=True):
            _, result, report = helper.run_selection(request, spec, state)
        self.assertTrue(report['passed'], report)
        self.assertEqual(result['search'], before)
        self.assertEqual(request['search'], before)


if __name__ == '__main__':
    unittest.main()
