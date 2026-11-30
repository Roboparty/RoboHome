import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import layout_recovery as recovery
from test_room_audit_rules import ent, scene, found, TABLE

class RecoveryLimits(unittest.TestCase):
    def test_failed_attempt_stops_before_more_asset_preparation(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            recovery.save(root/'request.json',dict(furniture=[]))
            recovery.save(root/'runtime.json',dict(layout_recovery_budget=dict(max_attempts=1,max_elapsed_s=60)))
            with patch.object(recovery,'find_layout_failure',side_effect=AssertionError('must stop first')):
                result=recovery.execute_with_recovery(root,root/'execution',root/'engine',
                    run_attempt=lambda c,o: 1,audit=lambda c,o:None)
            ledger=recovery.read(root/'layout_recovery_execution.json')
            self.assertEqual(result,1)
            self.assertEqual(ledger['status'],'recovery_attempt_budget_exhausted')
            self.assertFalse(ledger['passed'])
            self.assertEqual(len(ledger['attempts']),1)

    def test_completed_success_at_limit_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            recovery.save(root/'request.json',dict(furniture=[]))
            recovery.save(root/'runtime.json',dict(layout_recovery_budget=dict(max_attempts=1,max_elapsed_s=60)))
            self.assertEqual(recovery.execute_with_recovery(root,root/'execution',root/'engine',
                run_attempt=lambda c,o:0,audit=lambda c,o:None),0)

    def test_elapsed_limit_preserves_failure_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            recovery.save(root/'request.json',dict(furniture=[]))
            recovery.save(root/'runtime.json',dict(layout_recovery_budget=dict(max_attempts=3,max_elapsed_s=1)))
            with patch.object(recovery.time,'monotonic',side_effect=[0,0,2]):
                self.assertEqual(recovery.execute_with_recovery(root,root/'execution',root/'engine',
                    run_attempt=lambda c,o:1,audit=lambda c,o:None),1)
            ledger=recovery.read(root/'layout_recovery_execution.json')
            self.assertEqual(ledger['status'],'recovery_time_budget_exhausted')
            self.assertEqual(len(ledger['attempts']),1)

    def test_invalid_limits_fail_closed(self):
        for config in [None,dict(max_attempts=True),dict(max_attempts=0),
                       dict(max_elapsed_s=float('nan')),dict(max_elapsed_s=-1),dict(typo=10)]:
            with self.subTest(config=config),self.assertRaises(ValueError):
                recovery.recovery_limits(dict(layout_recovery_budget=config))

class OriginalRequirementsBinding(unittest.TestCase):
    def test_recovery_cannot_synchronously_trim_original_and_ledger(self):
        from acceptance_evidence import load_case_evidence
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);final=root/'layout_recovery/attempt_002';final.mkdir(parents=True)
            recovery.save(root/'source_request.json',dict(entities=[dict(entity_id='a'),dict(entity_id='b')]))
            recovery.save(final/'source_request.json',dict(entities=[dict(entity_id='a')]))
            recovery.save(root/'layout_recovery_execution.json',dict(final_case=str(final)))
            bundle=load_case_evidence(root)
            self.assertTrue(any(x['stage']=='inventory' and 'differs_from_root' in x['error']
                                for x in bundle['evidence_errors']))
            self.assertFalse(bundle['bindings']['inventory'])

class RuntimePolicy(unittest.TestCase):
    def test_batch_policy_persisted_for_native_child(self):
        from task_scene_pipeline import configure_stability_runtime
        runtime={}
        configure_stability_runtime(runtime,{'RHG_DOOR_LEAF_FALLBACK_POLICY':'open_internal_v1'})
        self.assertEqual(runtime['door_leaf_fallback_policy'],'open_internal_v1')
        self.assertEqual(runtime['layout_recovery_budget'],dict(max_attempts=12,max_elapsed_s=3600))
    def test_default_and_template_policy_preserved(self):
        from task_scene_pipeline import configure_stability_runtime
        self.assertEqual(configure_stability_runtime({}, {})['door_leaf_fallback_policy'],'strict')
        self.assertEqual(configure_stability_runtime(dict(door_leaf_fallback_policy='open_internal_v1'), {})['door_leaf_fallback_policy'],'open_internal_v1')
    def test_invalid_batch_policy_rejected(self):
        from task_scene_pipeline import configure_stability_runtime
        with self.assertRaises(ValueError):
            configure_stability_runtime({}, {'RHG_DOOR_LEAF_FALLBACK_POLICY':'ignore_all'})
    
class OutdoorContract(unittest.TestCase):
    def table(self,width,function='outdoor_surface',room='bal'):
        return ent('outdoor_table','dining_table',room,(11.3,1.5),(width,.7),
                   furnishing_function=function)
    def test_explicit_outdoor_table_uses_selection_limit(self):
        for width in [.9,1.0]:
            manifest=scene(TABLE,self.table(width))
            self.assertEqual(found(manifest,'room_content_forbidden','fail'),[])
            self.assertEqual(found(manifest,'duplicate_in_home','fail'),[])
    def test_oversized_outdoor_table_still_fails(self):
        self.assertTrue(found(scene(TABLE,self.table(1.01)),'room_content_forbidden','fail'))
    def test_untyped_table_keeps_legacy_limit(self):
        self.assertTrue(found(scene(TABLE,self.table(.9,None)),'room_content_forbidden','fail'))
    def test_outdoor_label_cannot_exempt_indoor_second_table(self):
        self.assertTrue(found(scene(TABLE,self.table(.9,room='din')),'duplicate_in_home','fail'))

if __name__=='__main__':unittest.main()
