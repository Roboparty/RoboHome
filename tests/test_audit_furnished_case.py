import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from audit_furnished_case import audit_case


class SavedCaseAuditTests(unittest.TestCase):
    def test_saved_coverage_uses_original_goals_and_bound_selection_ledger(self):
        from furnishing_fulfillment import project_available_furnishing
        import copy
        for tamper in (False,True):
            with self.subTest(tamper=tamper),tempfile.TemporaryDirectory() as tmp:
                case=Path(tmp);out,_,_=self.fixture(case)
                request=json.loads((case/'request.json').read_text())
                spec=json.loads((case/'approved_scene_spec.json').read_text())
                original=copy.deepcopy(request)
                for rule in original['furniture']:
                    rule.pop('candidate_record_ids',None);rule.pop('candidate_asset_ids',None)
                _,_,ledger=project_available_furnishing(request,spec,original=original,
                    stop_reason='ready_for_native_layout')
                docs={'source_request.json':original,'qualified_goal_request.json':request,
                    'furnishing_fulfillment.json':ledger,
                    'dynamic_selection.json':{'passed':True,'fulfillment':copy.deepcopy(ledger)}}
                if tamper:docs['dynamic_selection.json']['fulfillment']['desired_entity_count']=900
                for name,doc in docs.items():(case/name).write_text(json.dumps(doc))
                if tamper:
                    with self.assertRaisesRegex(ValueError,'ledger differs'):audit_case(case,out)
                else:
                    receipt=audit_case(case,out)
                    self.assertEqual(receipt['furnishing_coverage']['saved_count'],1)
                    self.assertTrue(receipt['furnishing_coverage']['all_targets_fulfilled'])

    def test_actual_manifest_hash_mismatch_stops_before_quality_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp);out=case/'execution';(out/'chain/round_01/attempt_01/geometry').mkdir(parents=True)
            manifest=out/'scene/composition_manifest.runtime.json';manifest.parent.mkdir();manifest.write_text('{"entities":[]}')
            (out/'result.json').write_text(json.dumps({'generated_manifest':str(manifest),'generated_manifest_sha256':'wrong'}))
            (out/'chain/round_01/attempt_01/geometry/result.json').write_text(json.dumps({'manifest_sha256':'wrong'}))
            with self.assertRaisesRegex(ValueError,'hash differs'):audit_case(case,out)
            self.assertFalse((case/'furnishing_evaluation.json').exists())

    def fixture(self,case,with_preview=False):
        from test_furnishing_suitability import scene,record,SuitabilityTests
        from furnishing_suitability import rank_furnishing
        request,spec=scene();source=record(2.75)
        request['furniture'][0]['candidate_record_ids']=['chosen']
        request,_=rank_furnishing(request,spec,{'chosen':source})
        out=case/'execution';attempt=out/'chain/round_01/attempt_01'
        manifest=attempt/'generated/scene/composition_manifest.runtime.json'
        manifest.parent.mkdir(parents=True)
        selected=dict(source,entity_id='item',room_id='living',category='sofa',pool_candidate_key='chosen')
        manifest.write_text(json.dumps({'entities':[selected]}))
        blend=manifest.parent/'scene.blend';blend.write_bytes(b'saved scene bytes')
        geometry=SuitabilityTests().saved();geometry.update(full_geometry_passed=True,full_geometry_complete=True,
            manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),scene_sha256=hashlib.sha256(blend.read_bytes()).hexdigest())
        gpath=attempt/'geometry/result.json';gpath.parent.mkdir()
        gpath.write_text(json.dumps(geometry))
        (out/'result.json').write_text(json.dumps(dict(generated_manifest=str(manifest),
            generated_manifest_sha256=geometry['manifest_sha256'],visibility_passed=True)))
        if with_preview:
            request['entities'][0]['procedural_placeholder'] = dict(
                dimensions_m=[2.75,.9,.85],tolerance_m=.05)
        for name,doc in [('request.json',request),('approved_scene_spec.json',spec),('deferred_requirements.json',{'requirements':[]})]:
            (case/name).write_text(json.dumps(doc))
        if with_preview:
            plan_path=case/'procedural_placeholders.json'
            plan={'schema':'rhg.procedural-placeholder-plan.v1','rows':[dict(
                entity_id='item',dimensions_m=[2.75,.9,.85],tolerance_m=.05)],
                'dimension_tolerance_m':.05}
            plan_path.write_text(json.dumps(plan))
            preview=case/'procedural_preview/preview.blend';preview.parent.mkdir()
            preview.write_bytes(b'preview scene')
            report_path=preview.parent/'procedural_preview_report.json'
            report={'schema':'rhg.procedural-placeholder-preview.v1','preview_built':True,
                'layout_qualified':False,'preview_sha256':hashlib.sha256(preview.read_bytes()).hexdigest(),
                'plan_sha256':hashlib.sha256(plan_path.read_bytes()).hexdigest()}
            report_path.write_text(json.dumps(report))
            receipt={'schema':'rhg.procedural-placeholder-preview-receipt.v1',
                'preview_path':str(preview),'preview_sha256':report['preview_sha256'],
                'plan_path':str(plan_path),'plan_sha256':report['plan_sha256'],
                'report_path':str(report_path),
                'report_sha256':hashlib.sha256(report_path.read_bytes()).hexdigest()}
            (case/'procedural_preview_receipt.json').write_text(json.dumps(receipt))
        return out,gpath,geometry

    def test_authenticated_saved_case_passes_only_scoped_furnishing_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp);out,_,_=self.fixture(case)
            receipt=audit_case(case,out)
            self.assertTrue(receipt['suitability']['qualified'])
            self.assertFalse(receipt['complete_home_accepted'])
            self.assertEqual(receipt['robot_execution'],'not_run')

    def test_placeholder_preview_is_bound_into_saved_case_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp);out,_,_=self.fixture(case,with_preview=True)
            receipt=audit_case(case,out)
            self.assertTrue(receipt['suitability']['qualified'])
            self.assertFalse(receipt['procedural_placeholder_preview']['layout_qualified'])

    def test_changed_placeholder_preview_bytes_stop_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            case=Path(tmp);out,_,_=self.fixture(case,with_preview=True)
            preview=Path(json.loads((case/'procedural_preview_receipt.json').read_text())['preview_path'])
            preview.write_bytes(b'tampered preview')
            with self.assertRaisesRegex(ValueError,'bytes differ'):
                audit_case(case,out)
            self.assertFalse((case/'furnishing_evaluation.json').exists())

    def test_existing_readback_identities_cannot_be_overwritten_by_manifest(self):
        for field,wrong in [('asset_id','wrong'),('asset_sha256','wrong'),('runtime_sha256','wrong'),
                            ('canonical_transform',[9]*16),('record_id','wrong'),('source_sha256','wrong')]:
            for scope in ('top','collision'):
                with self.subTest(field=field,scope=scope),tempfile.TemporaryDirectory() as tmp:
                    case=Path(tmp);out,gpath,geometry=self.fixture(case)
                    rb=geometry['entity_readbacks']['item']
                    target=rb if scope=='top' else rb.setdefault('collision_representation',{})
                    target[field]=wrong;gpath.write_text(json.dumps(geometry))
                    with self.assertRaisesRegex(ValueError,'identity mismatch'):audit_case(case,out)
                    self.assertFalse((case/'furnishing_evaluation.json').exists())

if __name__=='__main__':unittest.main()


def test_budget_gap_saved_case_replays_qualified_evidence(tmp_path):
    import copy
    from furnishing_fulfillment import fingerprint,project_available_furnishing
    out,_,_=SavedCaseAuditTests().fixture(tmp_path)
    qualified=json.loads((tmp_path/'request.json').read_text())
    spec=json.loads((tmp_path/'approved_scene_spec.json').read_text())
    qualified.setdefault('constraints',{})['furnishing']={'quantity_program':{'residential_profile':{'name':'balanced_visual_v1'}}}
    qualified['entities'].append(dict(entity_id='rug',category='rug',role='rug',room_id='living',requirements={'best_effort_furnishing':True}))
    qualified['furniture'].append(dict(entity_id='rug',candidate_record_ids=[]))
    original=copy.deepcopy(qualified)
    for rule in original['furniture']:
        rule.pop('candidate_record_ids',None);rule.pop('candidate_asset_ids',None)
    evidence=dict(policy='balanced_optional_budget_v1',original_request_sha256=fingerprint(original),declared_max_rounds=1,completed_rounds=1,status='retrieval_round_budget_reached',qualified_request=qualified,qualified_request_sha256=fingerprint(qualified))
    request,_,ledger=project_available_furnishing(qualified,spec,original=original,stop_reason='retrieval_round_budget_reached',budget_evidence=evidence)
    for name,doc in {'request.json':request,'source_request.json':original,'qualified_goal_request.json':qualified,'furnishing_fulfillment.json':ledger,'dynamic_selection.json':dict(passed=True,fulfillment=ledger)}.items():
        (tmp_path/name).write_text(json.dumps(doc))
    receipt=audit_case(tmp_path,out)
    assert receipt['furnishing_coverage']['passed']
    assert not receipt['furnishing_coverage']['all_targets_fulfilled']
