
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


class OverlayTests(unittest.TestCase):
    def prepare(self,root,record,*,delivery=False):
        import annotation_overlay as overlay
        source = root/'asset.glb'
        source.write_bytes(b'geometry')
        record.setdefault('asset_id','asset')
        record.setdefault('canonical_path',str(source))
        proof = root/'proof.json'
        proof.write_text(json.dumps({'source_paths':{'canonical_path':str(source),'runtime_path':str(source),'asset_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'runtime_sha256':hashlib.sha256(source.read_bytes()).hexdigest()}}))
        record.setdefault('fields',{})['asset_entry'] = {'status':'confirmed','strict_status':'confirmed','strict_evidence':{'proof_ref':{'result_path':str(proof),'result_sha256':hashlib.sha256(proof.read_bytes()).hexdigest()}}}
        snapshot = root/'ledger.jsonl'
        snapshot.write_text(json.dumps(record)+'\n')
        digest = hashlib.sha256(snapshot.read_bytes()).hexdigest()
        for name in ('independent_verification.json','scope_boundary_verification.json'):
            (root/name).write_text(json.dumps({'verified':True,'ledger_sha256':digest}))
        options = {}
        if delivery:
            import inspect
            self.assertIn('delivery_receipt',inspect.signature(overlay.prepare_snapshot).parameters)
            audit=root/'independent_verification.json'
            audit.write_text(json.dumps({'verified':True,'ledger_sha256':digest,'component_only':True,
                'all_current_children_and_direction9_preserved':True,'all_nonfunction_fields_topmetadata_runtime_preserved':True}))
            audit_sha=hashlib.sha256(audit.read_bytes()).hexdigest()
            closed=root/'VERIFIED_CLOSED.json'
            closed.write_text(json.dumps({'verified':True,'closed':True,'ledger_sha256':digest,'audit_sha256':audit_sha}))
            receipt=root/'VERIFIED_CURRENT_ACCEPTANCE.json'
            receipt.write_text(json.dumps({'verified':True,'closed':True,
                'ledger_ref':{'path':str(snapshot),'sha256':digest},
                'independent_audit_ref':{'path':str(audit),'sha256':audit_sha},
                'closed_ref':{'path':str(closed),'sha256':hashlib.sha256(closed.read_bytes()).hexdigest()}}))
            (root/'scope_boundary_verification.json').unlink()
            options={'delivery_receipt':receipt,'expected_delivery_sha256':hashlib.sha256(receipt.read_bytes()).hexdigest()}
        lookup,report = overlay.prepare_snapshot(snapshot,root/'cache',digest,**options)
        return lookup,dict(asset_id='asset',canonical_path=str(source),dimensions_m=[1,1,1]),source,report

    def test_current_delivery_receipts_bind_snapshot_audit_closure_and_scope(self):
        import annotation_overlay as overlay
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            lookup,item,_,report=self.prepare(root,{},delivery=True)
            self.assertEqual(report['identity']['overlay_schema'],2)
            self.assertEqual(report['identity']['delivery']['format'],'verified_current_acceptance_v1')
            self.assertFalse((root/'scope_boundary_verification.json').exists())
            receipt=root/'VERIFIED_CURRENT_ACCEPTANCE.json'
            options={'delivery_receipt':receipt,'expected_delivery_sha256':hashlib.sha256(receipt.read_bytes()).hexdigest()}
            _,warm=overlay.prepare_snapshot(root/'ledger.jsonl',root/'cache',report['identity']['snapshot_sha256'],**options)
            self.assertTrue(warm['cache_hit'])
            with self.assertRaisesRegex(ValueError,'delivery.*hash'):
                overlay.prepare_snapshot(root/'ledger.jsonl',root/'cache',report['identity']['snapshot_sha256'],
                    delivery_receipt=receipt,expected_delivery_sha256='0'*64)
            audit=root/'independent_verification.json'
            audit.write_text(audit.read_text()+' ')
            with self.assertRaisesRegex(ValueError,'audit.*hash'):
                overlay.prepare_snapshot(root/'ledger.jsonl',root/'cache',report['identity']['snapshot_sha256'],**options)

    def test_new_delivery_requires_explicit_scope_and_closed_evidence(self):
        import annotation_overlay as overlay
        for broken in ('scope','closed'):
            with self.subTest(broken=broken),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                _,_,_,report=self.prepare(root,{},delivery=True)
                receipt_path=root/'VERIFIED_CURRENT_ACCEPTANCE.json'
                receipt=json.loads(receipt_path.read_text())
                target=root/('independent_verification.json' if broken=='scope' else 'VERIFIED_CLOSED.json')
                data=json.loads(target.read_text())
                data['component_only' if broken=='scope' else 'closed']=False
                target.write_text(json.dumps(data))
                ref='independent_audit_ref' if broken=='scope' else 'closed_ref'
                receipt[ref]['sha256']=hashlib.sha256(target.read_bytes()).hexdigest()
                if broken=='scope':
                    closed=root/'VERIFIED_CLOSED.json'
                    closed_record=json.loads(closed.read_text())
                    closed_record['audit_sha256']=receipt['independent_audit_ref']['sha256']
                    closed.write_text(json.dumps(closed_record))
                    receipt['closed_ref']['sha256']=hashlib.sha256(closed.read_bytes()).hexdigest()
                receipt_path.write_text(json.dumps(receipt))
                with self.assertRaisesRegex(ValueError,'scope' if broken=='scope' else 'closure'):
                    overlay.prepare_snapshot(root/'ledger.jsonl',root/'cache',report['identity']['snapshot_sha256'],
                        delivery_receipt=receipt_path,expected_delivery_sha256=hashlib.sha256(receipt_path.read_bytes()).hexdigest())

    def test_confirmed_semantic_and_function_roles_are_used_for_matching(self):
        import annotation_overlay as overlay
        import bind_fixed_layout as binding
        with tempfile.TemporaryDirectory() as tmp:
            fields={'semantic':{'status':'confirmed','strict_status':'confirmed','value':{'canonical_role':'kitchen_wall_cabinet'}},
                    'function':{'status':'confirmed','strict_status':'confirmed','value':{'functional_slots':['kitchen_upper_cabinet'],'function_tags':['storage']}}}
            lookup,item,_,_=self.prepare(Path(tmp),{'fields':fields})
            result,report=overlay.apply_overlay([dict(item,category='cabinet',quality_tier='A')],lookup)
            self.assertTrue(binding.semantic_match('upper_cabinet',result[0]))
            self.assertFalse(binding.semantic_match('kitchen_counter',result[0]))
            self.assertEqual(result[0]['quality_tier'],'A')
            self.assertEqual(report['role_matching_count'],1)
            self.assertTrue(result[0]['annotation_role_contract']['source_version_verified'])

    def test_pending_field_evidence_does_not_override_confirmed_role(self):
        import annotation_overlay as overlay
        with tempfile.TemporaryDirectory() as tmp:
            fields={'semantic':{'status':'confirmed','strict_status':'confirmed','value':{'canonical_role':'bed'}},
                    'function':{'status':'confirmed','strict_status':'confirmed','value':{'functional_slots':['side_table']},
                                'strict_evidence':{'status':'pending'}}}
            lookup,item,_,_=self.prepare(Path(tmp),{'fields':fields})
            result,_=overlay.apply_overlay([item],lookup)
            self.assertEqual(result[0]['annotation_role_contract']['roles'],['bed'])
            self.assertFalse(result[0]['annotation_role_contract']['conflict'])

    def test_delivery_configuration_requires_explicit_path_and_digest_pair(self):
        from runtime_configuration import load_configuration
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            config=root/'configuration.json'
            config.write_text(json.dumps({'annotation_delivery_receipt':'receipt.json','annotation_delivery_receipt_sha256':None}))
            with self.assertRaisesRegex(ValueError,'configured together'):
                load_configuration(config,root)
            config.write_text(json.dumps({'annotation_delivery_receipt':'receipt.json','annotation_delivery_receipt_sha256':'a'*64}))
            resolved=load_configuration(config,root)
            self.assertEqual(resolved['annotation_delivery_receipt'],str((root/'receipt.json').resolve()))
            config.write_text(json.dumps({'annotation_delivery_receipt':'receipt.json','annotation_delivery_receipt_sha256':'no_hash'}))
            with self.assertRaisesRegex(ValueError,'hex digest'):
                load_configuration(config,root)

    def test_component_roles_require_exact_component_identity(self):
        import annotation_overlay as overlay
        with tempfile.TemporaryDirectory() as tmp:
            fields={'function':{'status':'confirmed','strict_status':'confirmed','value':{'functional_slots':['upper_cabinet'],'function_tags':['storage']},
                                'strict_evidence':{'scope':'component_only','component_id':'door_A'}}}
            lookup,item,_,_=self.prepare(Path(tmp),{'fields':fields})
            wrong=dict(item,annotation_component_scope='door_B')
            matched=dict(item,annotation_component_scope='door_A')
            result,_=overlay.apply_overlay([item,wrong,matched],lookup)
            for candidate in result[:2]:
                self.assertNotIn('annotation_function_tags',candidate)
                self.assertFalse(candidate.get('annotation_role_contract',{}).get('roles'))
            self.assertEqual(result[2]['annotation_role_contract']['roles'],['upper_cabinet'])

    def test_new_compact_lookup_preserves_units_and_candidate_component_status(self):
        import annotation_overlay as overlay
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            fields={'units_and_up_axis':{'status':'confirmed','value':{'unit':'m','up_axis':'Z'}},
                    'function':{'status':'candidate','strict_status':'candidate','candidates':[{'component_id':'door_A','status':'candidate','functional_slots':['upper_cabinet']}]}}
            lookup,item,_,_=self.prepare(Path(tmp),{'fields':fields},delivery=True)
            with sqlite3.connect(lookup) as connection:
                record=json.loads(connection.execute('SELECT record_json FROM annotations').fetchone()[0])
            self.assertEqual(record['fields']['units_and_up_axis']['value']['unit'],'m')
            self.assertEqual(record['fields']['function']['candidates'][0]['status'],'candidate')
            candidates,report=overlay.apply_overlay([item],lookup)
            self.assertFalse(candidates[0].get('annotation_role_contract',{}).get('roles'))
            self.assertFalse(report['formal_acceptance_promoted'])

    def test_confirmed_dimensions_and_exact_path_alias(self):
        import annotation_overlay as overlay
        with tempfile.TemporaryDirectory() as tmp:
            lookup,item,_,report = self.prepare(Path(tmp),{'fields':{'dimensions':{'status':'confirmed','strict_status':'confirmed','value':{'dimensions_m':[2,3,4],'measurement_frame':'canonical_X_Y_Z_extents','unit':'m'},'strict_evidence':{'canonical_transform':[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]}}}})
            # A format label alone is not unit/frame/pose evidence.
            result,_ = overlay.apply_overlay([item],lookup)
            self.assertEqual(result[0]['dimensions_m'],[1,1,1])
            self.assertEqual(result[0]['annotation_dimension_consumption']['reason'],'unit_evidence_missing')
            self.assertEqual(result[0]['annotation_dimension_consumption']['action'],'hint')

    def test_matching_dimension_contract_and_probe_conflict(self):
        import annotation_overlay as overlay
        identity = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        with tempfile.TemporaryDirectory() as tmp:
            fields = {'dimensions': {'status':'confirmed','strict_status':'pending',
                       'value': {'dimensions_m':[2,3,4], 'measurement_frame':'canonical_X_Y_Z_extents','unit':'m'},
                       'strict_evidence': {'status':'confirmed','scope':'whole_object',
                         'unit_evidence':{'verified':True,'unit':'m','method':'authored_meters_per_unit','meters_per_unit':1},
                         'canonical_transform':identity,'pose':{'kind':'authored_default','frame':1}}}}
            lookup,item,_,_ = self.prepare(Path(tmp),{'fields':fields})
            result,report = overlay.apply_overlay([item],lookup)
            self.assertEqual(result[0]['dimensions_m'],[2,3,4])
            self.assertEqual(result[0]['metadata_source_dimensions_m'],[1,1,1])
            aliased,alias_report=overlay.apply_overlay([dict(item,asset_id='exact-path-alias')],lookup)
            self.assertEqual(aliased[0]['dimensions_m'],[2,3,4])
            self.assertEqual(alias_report['matched_ids'][0]['match_kind'],'exact_resolved_source_path_alias')
            prepared = dict(passed=True,dimensions_m=[2,3,5],canonical_transform=identity,
                            asset_sha256=result[0]['annotation_overlay']['source_proof']['asset_sha256'],
                            runtime_sha256=result[0]['annotation_overlay']['source_proof']['runtime_sha256'],
                            canonical_path=item['canonical_path'],runtime_path=item['canonical_path'])
            reconciled = overlay.reconcile_geometry_dimensions(result[0],prepared)
            self.assertEqual(reconciled['dimensions_m'],[2,3,5])
            self.assertTrue(reconciled['annotation_dimension_consumption']['conflict'])
            self.assertEqual(reconciled['annotation_dimension_consumption']['effective_authority'],'current_source_geometry_probe')
            self.assertEqual(reconciled['annotation_dimension_consumption']['resolution'],'probe_retained_annotation_excluded_from_final_fit')
            self.assertEqual(reconciled['annotation_dimension_consumption']['source_identity']['identity_authority'],'current_validated_geometry_probe')
            self.assertEqual(reconciled['annotation_dimension_consumption']['source_identity']['asset_sha256'],prepared['asset_sha256'])
            self.assertEqual(reconciled['annotation_dimension_consumption']['historical_annotation_source_identity']['asset_sha256'],prepared['asset_sha256'])
            self.assertEqual(overlay.dimension_consumption_report([reconciled],report)['preparation_avoided_count'],0)
            changed_pose=dict(prepared,geometry_pose={'kind':'joint_values','values':[1]})
            incomparable=overlay.reconcile_geometry_dimensions(result[0],changed_pose)
            self.assertFalse(incomparable['annotation_dimension_consumption']['conflict'])
            self.assertEqual(incomparable['annotation_dimension_consumption']['resolution'],'not_comparable_identity_frame_or_pose')

    def test_dimension_units_transform_scope_pose_and_hint(self):
        import annotation_overlay as overlay
        identity = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        record = {'asset_id':'a','canonical_path':'source','source_proof':{'verified':True},'fields':{
          'dimensions':{'status':'confirmed','strict_evidence':{'status':'confirmed','scope':'whole_object',
             'unit_evidence':{'verified':True,'unit':'m','meters_per_unit':1,'method':'authored_meters_per_unit'},
             'canonical_transform':identity,'pose':{'kind':'authored_default','frame':1}},
             'value':{'dimensions_m':[2,3,4],'unit':'m','measurement_frame':'canonical_X_Y_Z_extents'}}}}
        candidate = {'asset_id':'a','dimensions_m':[1,1,1]}
        import copy
        cases = [('unit','cm','unit_mismatch'),('measurement_frame','render_frame','frame_mismatch')]
        for key,value,reason in cases:
            altered=copy.deepcopy(record);altered['fields']['dimensions']['value'][key]=value
            self.assertEqual(overlay.dimension_decision(candidate,altered,True)['reason'],reason)
        changed = dict(candidate,canonical_transform=[-1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1])
        self.assertEqual(overlay.dimension_decision(changed,record,True)['reason'],'canonical_transform_mismatch')
        self.assertEqual(overlay.dimension_decision(dict(candidate,source_component_provenance={'component':'top'}),record,True)['reason'],'component_scope_mismatch')
        self.assertEqual(overlay.dimension_decision(dict(candidate,geometry_pose={'kind':'joint_values','values':[1]}),record,True)['reason'],'pose_mismatch')
        hint=copy.deepcopy(record);hint['fields']['dimensions']['status']='measured_unverified';hint['fields']['dimensions']['strict_evidence']['status']='pending'
        self.assertEqual(overlay.dimension_decision(candidate,hint,True)['action'],'hint')
        self.assertEqual(overlay.dimension_decision(candidate,hint,True)['annotated_status'],'measured_unverified')

    def test_source_mismatch_does_not_reuse(self):
        import annotation_overlay as overlay
        with tempfile.TemporaryDirectory() as tmp:
            lookup,item,source,_ = self.prepare(Path(tmp),{'fields':{'function':{'status':'confirmed','strict_status':'confirmed','value':{'function_tags':['storage']}}}})
            source.write_bytes(b'changed')
            result,consumption = overlay.apply_overlay([item],lookup)
            self.assertFalse(result[0]['annotation_overlay']['source_version_verified'])
            self.assertEqual(consumption['reused_fields'],{})

    def test_component_frame_blocked_candidate_and_missing(self):
        import annotation_overlay as overlay
        with tempfile.TemporaryDirectory() as tmp:
            fields = {'dimensions':{'status':'confirmed','strict_status':'confirmed','value':{'dimensions_m':[9,9,9],'measurement_frame':'render_frame','unit':'m'}},'direction':{'status':'blocked','value':{'front_axis':'+X'}},'function':{'status':'candidate','strict_status':'candidate','value':{'function_tags':['storage']},'strict_evidence':{'scope':'component_only'}}}
            lookup,item,_,_ = self.prepare(Path(tmp),{'fields':fields})
            result,report = overlay.apply_overlay([item,dict(item,asset_id='missing',canonical_path=_fixture_path('missing'))],lookup)
            self.assertEqual(result[0]['dimensions_m'],[1,1,1])
            self.assertEqual(result[0]['annotation_overlay']['fields']['function']['status'],'candidate')
            self.assertNotIn('direction',result[0]['annotation_overlay']['hints'])
            self.assertEqual(result[0]['annotation_overlay']['excluded_fields']['function'],'component_scope_mismatch')
            self.assertEqual(report['missing_assets'],1)
            self.assertEqual(result[1]['annotation_dimension_consumption']['reason'],'annotation_not_found')
            final=overlay.reconcile_geometry_dimensions(result[1],dict(passed=True,dimensions_m=[1,2,3],asset_sha256='current-source',runtime_sha256='current-runtime',canonical_path=_fixture_path('missing'),runtime_path=_fixture_path('derived'),canonical_transform=overlay.IDENTITY_TRANSFORM,source_frame_contract={'units':None,'up_axis':None}))
            receipt=final['annotation_dimension_consumption']
            self.assertFalse(receipt['source_version_verified'])
            self.assertIsNone(receipt['historical_annotation_source_identity']['asset_sha256'])
            self.assertEqual(receipt['source_identity']['asset_sha256'],'current-source')
            self.assertEqual(receipt['source_identity']['runtime_sha256'],'current-runtime')
            self.assertIsNone(receipt['source_identity']['source_frame_contract']['units'])

    def test_candidate_status_retained_without_proof_promotion(self):
        import annotation_overlay as overlay
        with tempfile.TemporaryDirectory() as tmp:
            lookup,item,_,_ = self.prepare(Path(tmp),{'fields':{'function':{'status':'candidate','strict_status':'candidate','value':{'function_tags':['storage']}}}})
            result,report = overlay.apply_overlay([item],lookup)
            self.assertEqual(result[0]['annotation_overlay']['hints']['function']['status'],'candidate')
            self.assertNotIn('annotation_function_tags',result[0])
            self.assertEqual(report['reused_fields'],{})

    def test_cache_reuse_and_lookup_tampering(self):
        import annotation_overlay as overlay
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lookup,item,_,report = self.prepare(root,{})
            second,second_report = overlay.prepare_snapshot(root/'ledger.jsonl',root/'cache',report['identity']['snapshot_sha256'])
            self.assertEqual(lookup,second)
            self.assertTrue(second_report['cache_hit'])
            with lookup.open('ab') as handle:
                handle.write(b'tampered')
            with self.assertRaisesRegex(ValueError,'integrity'):
                overlay.apply_overlay([item],lookup)

    def test_receipts_and_hash_are_mandatory(self):
        import annotation_overlay as overlay
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snapshot = root/'ledger.jsonl'
            snapshot.write_text('{}\n')
            with self.assertRaises(ValueError):
                overlay.prepare_snapshot(snapshot,root/'cache','0'*64)

    def test_bounded_dimension_cache_upgrade_and_restore(self):
        import annotation_overlay as overlay
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            lookup,item,_,_=self.prepare(root,{})
            snapshot=root/'ledger.jsonl'
            before=hashlib.sha256(lookup.read_bytes()).hexdigest()
            cache,first=overlay.prepare_dimension_cache(lookup)
            self.assertEqual(first['dimension_consumer_schema'],2)
            self.assertFalse(first['snapshot_reparsed'])
            snapshot.unlink()
            cache2,second=overlay.prepare_dimension_cache(lookup)
            self.assertEqual(cache,cache2)
            self.assertTrue(second['cache_hit'])
            self.assertEqual(hashlib.sha256(lookup.read_bytes()).hexdigest(),before)
