"""[claude] C13 unit checks."""
import inspect, os, unittest
import layout_recovery as lr
import layout_recovery_evidence as ev


class C13(unittest.TestCase):
    def test_support_pair_receipt_scope(self):
        sel = dict(status='support_pair_candidates_exhausted', passed=False, errors=[],
                   support_blocked_pairs=[['table', 't1', 'lamp', 'l1']], excluded_by_need={'lamp': ['l1']})
        self.assertTrue(ev.valid_failed_selection(sel, 'lamp', {'lamp': ['l1']}))
        self.assertTrue(ev.valid_failed_selection(sel, 'table', {}))
        self.assertFalse(ev.valid_failed_selection(sel, 'bed', {}))
        self.assertFalse(ev.valid_failed_selection(dict(sel, support_blocked_pairs=[]), 'lamp', {}))
        old = dict(status='layout_recovery_candidates_exhausted', passed=False, errors=[],
                   layout_unresolved_entities=['sofa'], excluded_by_need={})
        self.assertTrue(ev.valid_failed_selection(old, 'sofa', {}))
        self.assertFalse(ev.valid_failed_selection(old, 'rug', {}))

    def test_balcony_table_not_core(self):
        orig = dict(entities=[dict(entity_id='bt', role='dining_table', furnishing_function='outdoor_surface'),
                              dict(entity_id='dt', role='dining_table', furnishing_function='dining'),
                              dict(entity_id='mc', category='media_console')])
        self.assertEqual(ev.core_layout_entities(orig), {'dt', 'mc'})

    def test_presearch_row_no_fallback(self):
        ents = [dict(entity_id='rug', room_id='r', category='rug', requirements=dict(best_effort_furnishing=True)),
                dict(entity_id='sofa', room_id='r', role='sofa', category='sofa', requirements=dict(best_effort_furnishing=True))]
        sel = dict(entities=ents, furniture=[]); orig = dict(entities=ents, furniture=[])
        rep = dict(status='search_budget_exhausted', rooms=[dict(room_id='r', passed=False, budget_exhausted=True,
                   budget_phase='candidate_preparation', nodes=0, conflict_evidence=[])])
        self.assertIsNone(ev.optional_omission(orig, sel, rep, ['rug'], {}, allow_budget_exhausted=True,
                                               prefer_priority=True, room_fallback=True))
        rep['rooms'][0].pop('budget_phase')
        self.assertEqual(ev.optional_omission(orig, sel, rep, ['rug'], {}, allow_budget_exhausted=True,
                                              prefer_priority=True, room_fallback=True), ('rug', ['rug']))

    def test_plan_recovery_policy_param(self):
        self.assertIn('policy', inspect.signature(lr.plan_recovery).parameters)
        self.assertIn('skip_omission_ids', inspect.signature(lr._plan_recovery).parameters)
        old = os.environ.pop('RHG_LAYOUT_RECOVERY_POLICY', None)
        try:
            p = lr.plan_recovery({'furniture': []}, {'entities': [], 'furniture': []}, {'passed': True}, {}, {},
                                 policy='stable_group_v1')
            self.assertNotIn('layout_recovery_policy', p)   # only omission plans carry it
            with self.assertRaises(ValueError):
                lr.plan_recovery({}, {}, {'passed': True}, {}, {}, policy='nope')
        finally:
            if old is not None: os.environ['RHG_LAYOUT_RECOVERY_POLICY'] = old
        self.assertIn('policy', inspect.signature(ev.proven_omission).parameters)

    def test_omission_error_prefixes(self):
        self.assertTrue('layout_omission_evidence_invalid: replacement_exhaustion_incomplete'.startswith(lr.OMISSION_REPLAY_ERRORS))
        self.assertFalse('layout_recovery_selection_unfinished: x'.startswith(lr.OMISSION_REPLAY_ERRORS))

    def test_search_defaults(self):
        import task_scene_setup
        src = inspect.getsource(task_scene_setup)
        for key in ("envelope_node_budget=int(os.environ.get('RHG_ENVELOPE_NODE_BUDGET', 2000))", 'partner_bound_after_partners=True', 'progress_snapshot_nodes=20000', 'relation_prefilter=True'):
            self.assertIn(key, src)


if __name__ == '__main__':
    unittest.main()
