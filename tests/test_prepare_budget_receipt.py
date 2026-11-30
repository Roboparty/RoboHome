"""Real prepare() request-boundary checks; expensive asset I/O is stubbed."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import contextlib

import recovery_search_budget as budget
import task_scene_pipeline as pipeline


class AssetBoundaryReached(Exception):
    pass


class PrepareBudgetReceiptTests(unittest.TestCase):
    def exercise_prepare(self, use_asset_plan, residential=False):
        from task_scene_setup import residential_plan
        import dynamic_selection
        import prepare_task_runtime
        import style_sources
        # Use the installed package paths even when tested as a small overlay.
        engine = Path(dynamic_selection.__file__).resolve().parent/'engine'
        with tempfile.TemporaryDirectory() as td, contextlib.ExitStack() as stack:
            case=Path(td);scene=case/'layout/fullhome_asset_v16_000';scene.mkdir(parents=True)
            floor_plan=residential_plan()
            (scene/'fullhome_asset_v16_000.blend').write_bytes(b'presence-only shell fixture; never opened')
            (scene/'composition_manifest.runtime.json').write_text(json.dumps({'floor_plan':floor_plan}))
            plan_path=case/'assets.json'
            plan_path.write_text(json.dumps({'sofa':['explicit_sofa_pin']}))
            captured={}
            # Preserve real parsing, compile_native_inputs, native_request,
            # furnished anchors, declare_seating_zone, apply_asset_plan, floor
            # plan identity and public prepare() ordering.
            def asset_stage(runtime,request,spec,folder,**kwargs):
                captured['request']=copy.deepcopy(request)
                captured['spec']=copy.deepcopy(spec)
                for name,value in [('runtime.json',runtime),('source_request.json',request),('request.json',request)]:
                    pipeline.save(folder/name,value)
                if residential:
                    effective=json.loads((folder/'runtime.json').read_text())
                    self.assertTrue(effective.get('window_scenery'))
                    from engine.source.scripts.internal.scene_generation.real_assets.presentation_windows import read_manifest
                    self.assertTrue(read_manifest(effective['window_scenery'])['assets'])
                captured['receipt']=budget.validate(folder)
                raise AssetBoundaryReached()
            stack.enter_context(patch.object(pipeline,'ENGINE',engine))
            stack.enter_context(patch.object(prepare_task_runtime,'prepare_runtime',
                return_value={'annotation_index':'fixture-assets','blender':'unused'}))
            stack.enter_context(patch.object(style_sources,'resolve_appearance_index',return_value=None))
            stack.enter_context(patch.object(dynamic_selection,'prepare_dynamic_domains',side_effect=asset_stage))
            stack.enter_context(patch.dict('os.environ',{
                'RHG_RECOVERY_SEARCH_BUDGET_POLICY':budget.POLICY,
                'RHG_DOOR_LEAF_FALLBACK_POLICY':'open_internal_v1'}))
            with self.assertRaises(AssetBoundaryReached):
                pipeline.prepare(case,case,seed=42,asset_plan=plan_path if use_asset_plan else None,
                    residential_profile='balanced_visual_v1' if residential else None)
            request=captured['request'];receipt=captured['receipt']
            from furnishing_fulfillment import fingerprint
            if residential:
                # Recovery may allocate a smaller per-attempt share of the
                # profile cap; scenery must not enlarge that search budget.
                self.assertGreater(request['search']['max_seconds_total'],0)
                self.assertLessEqual(request['search']['max_seconds_total'],240)
            else:
                self.assertEqual(request['search']['max_seconds_total'],540)
            self.assertEqual(receipt['effective_source_request_sha256'],fingerprint(request))
            self.assertEqual(request['floor_plan_sha256'],fingerprint(floor_plan))
            self.assertTrue(any(z['zone_id']=='living_seating' for z in request['furnishing_zones']))
            if use_asset_plan:
                rule=next(r for r in request['furniture'] if r['entity_id']=='sofa')
                self.assertEqual(rule['candidate_asset_ids'],['explicit_sofa_pin'])
            # Exactly the identity copied by selection survives the unchanged
            # receipt validator, and authored identity/pin tampering is rejected.
            tampered=copy.deepcopy(request)
            tampered['floor_plan_sha256']='different-plan'
            pipeline.save(case/'source_request.json',tampered)
            with self.assertRaisesRegex(ValueError,'receipt_mismatch'):
                budget.validate(case)
            pipeline.save(case/'source_request.json',request)
            retry=case/'retry';retry.mkdir()
            for name in ['runtime.json','source_request.json','request.json']:
                (retry/name).write_bytes((case/name).read_bytes())
            budget.copy_to_retry(case,retry)
            self.assertEqual(budget.validate(retry),receipt)

    def test_real_prepare_receipt_includes_seating_zone_and_floor_identity(self):
        self.exercise_prepare(False)

    def test_real_prepare_receipt_includes_explicit_asset_plan_pin(self):
        self.exercise_prepare(True)

    def test_residential_prepare_serializes_usable_exterior_manifest(self):
        self.exercise_prepare(False, residential=True)
