"""Source-bound regressions for the selection to native installation boundary."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str((Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'))

from installation_contracts import bind_installation_contracts

MATRIX = [1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.]


class InstallationContractsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def catalog(self, modes, *, status='measured', method='source_authored_support_semantics'):
        rows, catalog = [], {}
        for ref, mode in modes.items():
            source = self.root/(ref+'.glb'); source.write_bytes(ref.encode())
            sha = hashlib.sha256(source.read_bytes()).hexdigest()
            evidence = self.root/(ref+'.evidence'); evidence.write_text('authored support '+mode)
            field = lambda v, s='verified': dict(value=v,status=s,evidence=['authored'])
            row = dict(schema_version='1.0.0',record_id='source-'+ref,asset_id=ref,scope_sha256='scope',
                identity=dict(source=field(dict(uri=str(source),sha256=sha)),
                              runtime=field(dict(uri=str(source),sha256=sha)),
                              canonical_transform=field(dict(matrix_row_major=MATRIX,units='m',up_axis='Z',handedness='right'))),
                attributes=dict(installation=dict(value=dict(type=mode),status=status,evidence=['authored'],
                    provenance=dict(method=method))),
                evidence_registry=dict(authored=dict(uri=str(evidence),sha256=hashlib.sha256(evidence.read_bytes()).hexdigest(),kind='source_authored_semantics')))
            rows.append(row)
            catalog[ref] = dict(pool_candidate_key=ref,asset_id=ref,asset_sha256=sha,runtime_sha256=sha,
                canonical_path=str(source),runtime_path=str(source),canonical_transform=MATRIX,
                dimensions_m=[.7,.4,.8],provisional_geometry_dimensions=False,source_geometry_probe_key='native-'+ref)
        records = self.root/'records.jsonl';records.write_text(''.join(json.dumps(r)+'\n' for r in rows))
        records_sha = hashlib.sha256(records.read_bytes()).hexdigest()
        delivery = self.root/'delivery.json';delivery.write_text(json.dumps(dict(release='final_20261014_r9',scope_sha256='scope',
            artifacts={'records.jsonl':dict(uri=str(records),sha256=records_sha)})))
        pointer = dict(delivery=str(delivery),sha256=hashlib.sha256(delivery.read_bytes()).hexdigest(),records_sha256=records_sha)
        for c in catalog.values():c['source_attribute_release']=copy.deepcopy(pointer)
        return catalog

    def request(self, category='range_hood'):
        child = dict(entity_id='kitchen__extraction__01',room_id='kitchen',role='range_hood',category=category,
                     furnishing_installation=dict(status='requires_native_installation_evidence',physical_qualified=False))
        if category != 'range_hood':child.update(entity_id='child',role='cabinet' if category in {'upper_cabinet','vanity'} else category)
        entities = [dict(entity_id='counter',room_id='kitchen',role='cabinet',category='kitchen_counter',wall_anchor='W'),
                    dict(entity_id='stove',room_id='kitchen',role='oven',category='stove',procedural_kind='cooktop',supported_by_entity_id='counter'),child]
        return dict(mode='pool',entities=entities,furniture=[dict(entity_id=e['entity_id'],candidate_record_ids=[ref],candidate_asset_ids=[ref])
            for e,ref in zip(entities,['counter','stove','child'])],relations=[],constraints=dict(keep='verbatim'))

    def bind(self, req=None, modes=None, **kw):
        return bind_installation_contracts(req or self.request(),self.catalog(modes or {'counter':'floor','stove':'surface','child':'wall'},**kw))

    def test_hood_enters_native_wall_height_branch_with_cooktop_relations(self):
        request=self.request(); original=copy.deepcopy(request)
        result,report=self.bind(request)
        hood=result['entities'][-1]
        self.assertEqual(hood['supported_by_entity_id'],'counter')
        self.assertEqual(hood['wall_anchor'],'W')
        self.assertEqual(hood['layout_slot_id'],'kitchen_range_hood')
        self.assertIn('above_wok_cooktop',hood['layout_relation'])
        from functional_layout import augment
        from source_support import support_mode
        relations=[];augment(result['entities'],relations)
        self.assertEqual(support_mode(hood),'wall')
        self.assertEqual(hood['_layout_parent_id'],'stove')
        self.assertTrue(any(r['kind']=='above' and r['object']=='stove' for r in relations))
        self.assertTrue(report['passed'])
        self.assertFalse(hood['furnishing_installation']['physical_qualified'])
        self.assertEqual(request,original)

    def test_ceiling_hood_is_rejected_without_rewriting_authored_wall_contract(self):
        req=self.request();req['entities'][-1].update(wall_anchor='W',layout_relation='wall_mounted above_wok_cooktop',supported_by_entity_id='counter')
        original=copy.deepcopy(req['entities'][-1]);out,report=self.bind(req,{'counter':'floor','stove':'surface','child':'ceiling'})
        self.assertEqual(out['entities'][-1],original)
        self.assertFalse(report['passed'])
        self.assertEqual(out['furniture'][-1]['candidate_record_ids'],[])
        self.assertIn('installation_type_ceiling',report['candidate_rejections'][0]['reason'])

    def test_raw_category_or_unknown_installation_never_becomes_wall_proof(self):
        for status in ['unknown','failed']:
            with self.subTest(status=status):
                out,report=self.bind(status=status)
                self.assertFalse(report['passed'])
                self.assertNotIn('layout_relation',out['entities'][-1])
                self.assertEqual(out['furniture'][-1]['candidate_record_ids'],[])

    def test_visual_inference_is_not_authored_mount_proof(self):
        out,report=self.bind(status='inferred',method='visual_installation_category')
        self.assertFalse(report['passed'])
        self.assertIn('unverified_visual_mount',report['candidate_rejections'][0]['reason'])

    def test_authored_inferred_type_routes_without_physical_certification(self):
        out,report=self.bind(status='inferred')
        self.assertTrue(report['passed'])
        self.assertEqual(report['entities'][0]['metadata_basis']['installation_status'],'inferred')
        self.assertFalse(out['entities'][-1]['furnishing_installation']['physical_qualified'])

    def test_missing_parent_rejects_candidate(self):
        req=self.request();req['entities']=req['entities'][-1:];req['furniture']=req['furniture'][-1:]
        out,report=self.bind(req)
        self.assertFalse(report['passed'])
        self.assertEqual(report['candidate_rejections'][0]['reason'],'same_room_cooktop_missing')

    def test_explicit_parent_and_prose_are_preserved(self):
        req=self.request();other=copy.deepcopy(req['entities'][0]);other.update(entity_id='counter2',wall_anchor='E');req['entities'].insert(0,other)
        req['furniture'].append(dict(entity_id='counter2',candidate_record_ids=['counter'],candidate_asset_ids=['counter']))
        req['entities'][-1].update(supported_by_entity_id='counter2',layout_relation='preserve_custom_constraint',wall_anchor='E')
        out,report=self.bind(req)
        self.assertTrue(report['passed'])
        self.assertEqual(out['entities'][-1]['supported_by_entity_id'],'counter2')
        self.assertIn('preserve_custom_constraint',out['entities'][-1]['layout_relation'])
        self.assertEqual(out['constraints'],req['constraints'])

    def test_explicit_cross_room_parent_rejected_not_rebound(self):
        req=self.request();req['entities'][0]['room_id']='other_kitchen';req['entities'][-1]['supported_by_entity_id']='counter'
        out,report=self.bind(req)
        self.assertFalse(report['passed'])
        self.assertEqual(out['entities'][-1]['supported_by_entity_id'],'counter')
        self.assertEqual(report['candidate_rejections'][0]['reason'],'installation_parent_room_mismatch')

    def test_other_room_stove_does_not_capture_native_hood_target(self):
        req=self.request();other=copy.deepcopy(req['entities'][1]);other.update(entity_id='other_stove',room_id='other_kitchen');req['entities'].insert(0,other)
        out,report=self.bind(req)
        from functional_layout import augment
        relations=[];augment(out['entities'],relations)
        self.assertTrue(report['passed']);self.assertEqual(out['entities'][-1]['_layout_parent_id'],'stove')

    def test_nonfirst_explicit_cooktop_is_rejected_as_unsupported_native_target(self):
        req=self.request();other=copy.deepcopy(req['entities'][1]);other['entity_id']='stove2';req['entities'].insert(1,other)
        req['furniture'].append(dict(entity_id='stove2',candidate_record_ids=['stove'],candidate_asset_ids=['stove']))
        req['relations']=[dict(kind='above',subject='kitchen__extraction__01',object='stove')]
        out,report=self.bind(req)
        self.assertFalse(report['passed'])
        self.assertEqual(out['relations'],req['relations'])
        self.assertEqual(report['candidate_rejections'][0]['reason'],'native_hood_target_conflicts_with_explicit_relation')

    def test_upper_cabinets_bind_room_local_counter_and_native_slot(self):
        req=self.request('upper_cabinet');out,report=self.bind(req)
        self.assertTrue(report['passed'])
        self.assertEqual(out['entities'][-1]['layout_slot_id'],'kitchen_upper_cabinet')
        self.assertIn('upper_cabinets_above_counter',out['entities'][-1]['layout_relation'])

    def test_source_frame_mismatch_is_rejected(self):
        catalog=self.catalog({'counter':'floor','stove':'surface','child':'wall'});catalog['child']['canonical_transform']=[0.]*16
        out,report=bind_installation_contracts(self.request(),catalog)
        self.assertFalse(report['passed'])
        self.assertIn('source_or_canonical_frame_mismatch',report['candidate_rejections'][0]['reason'])

    def test_missing_source_release_does_not_trust_raw_mount_field(self):
        catalog=self.catalog({'counter':'floor','stove':'surface','child':'wall'});catalog['child'].pop('source_attribute_release');catalog['child']['installation']={'type':'wall','status':'verified'}
        out,report=bind_installation_contracts(self.request(),catalog)
        self.assertFalse(report['passed'])
        self.assertEqual(report['candidate_rejections'][0]['reason'],'source_installation_evidence_unavailable')

    def test_pinned_rejected_candidate_remains_explicitly_blocked(self):
        req=self.request();req['furniture'][-1].update(record_id='child',asset_id='child',source_sha256='pin')
        out,report=self.bind(req,{'counter':'floor','stove':'surface','child':'ceiling'})
        self.assertEqual(out['furniture'][-1]['record_id'],'child')
        self.assertEqual(out['furniture'][-1]['asset_id'],'child')
        self.assertEqual(out['furniture'][-1]['source_sha256'],'pin')
        self.assertTrue(report['candidate_rejections'][0]['hard_pin_blocked'])

    def test_actual_case01_ceiling_visual_mount_is_rejected_with_basis(self):
        out,report=self.bind(modes={'counter':'floor','stove':'surface','child':'ceiling'},status='inferred',method='visual_installation_category')
        self.assertFalse(report['passed'])
        row=report['candidate_rejections'][0]
        self.assertEqual(row['entity_id'],'kitchen__extraction__01')
        self.assertEqual(row['metadata_basis']['installation_type'],'ceiling')
        self.assertEqual(row['metadata_basis']['installation_status'],'inferred')
        self.assertNotIn('wall_anchor',out['entities'][-1])

    def test_mirror_uses_qualified_room_local_vanity_parent(self):
        req=self.request('mirror');req['entities'][0].update(category='vanity',role='cabinet')
        out,report=self.bind(req)
        self.assertTrue(report['passed'])
        self.assertEqual(out['entities'][-1]['supported_by_entity_id'],'counter')
        self.assertEqual(out['entities'][-1]['layout_slot_id'],'bath_mirror')
        from source_support import support_mode
        self.assertEqual(support_mode(out['entities'][-1]),'wall')

    def test_floor_vanity_preserves_existing_floor_contract(self):
        req=self.request('vanity');req['entities'][-1].update(base_z_m=0.,layout_relation='authored_floor_vanity')
        out,report=self.bind(req,{'counter':'floor','stove':'surface','child':'floor'})
        self.assertTrue(report['passed'])
        self.assertEqual(out['entities'][-1]['layout_relation'],'authored_floor_vanity')
        self.assertNotIn('supported_by_entity_id',out['entities'][-1])

    def test_missing_evidence_file_is_configuration_failure_not_fallback(self):
        catalog=self.catalog({'counter':'floor','stove':'surface','child':'wall'});(self.root/'child.evidence').unlink()
        out,report=bind_installation_contracts(self.request(),catalog)
        self.assertFalse(report['passed'])
        self.assertTrue(report['configuration_errors'])
        self.assertFalse(report['candidate_rejections'])
        self.assertEqual(out['furniture'][-1]['candidate_record_ids'],['child'])

    def test_mutated_cached_release_is_not_reused(self):
        catalog=self.catalog({'counter':'floor','stove':'surface','child':'wall'})
        _,report=bind_installation_contracts(self.request(),catalog)
        self.assertTrue(report['passed'])
        records=self.root/'records.jsonl';records.write_text(records.read_text()+' ')
        out,report=bind_installation_contracts(self.request(),catalog)
        self.assertFalse(report['passed'])
        self.assertTrue(report['configuration_errors'])
        self.assertEqual(out['furniture'][-1]['candidate_record_ids'],['child'])

    def test_explicit_above_and_support_parent_conflict_is_not_overwritten(self):
        req=self.request('upper_cabinet');other=copy.deepcopy(req['entities'][0]);other['entity_id']='counter2'
        req['entities'].insert(0,other);req['furniture'].append(dict(entity_id='counter2',candidate_record_ids=['counter']))
        req['entities'][-1]['supported_by_entity_id']='counter2'
        req['relations']=[dict(kind='above',subject='child',object='counter')]
        out,report=self.bind(req)
        self.assertFalse(report['passed'])
        self.assertEqual(report['candidate_rejections'][0]['reason'],'conflicting_explicit_installation_parents')
        self.assertEqual(out['relations'],req['relations'])

    def test_no_implicit_all_catalog_domain_expansion(self):
        req=self.request();req['furniture'][-1]['candidate_record_ids']=[]
        out,report=self.bind(req)
        self.assertFalse(report['passed'])
        self.assertEqual(out['furniture'][-1]['candidate_record_ids'],[])
        self.assertFalse(report['candidate_rejections'])

    def test_unqualified_existing_parent_is_pending_not_asset_rejection(self):
        req=self.request();req['furniture'][0]['candidate_record_ids']=[]
        out,report=self.bind(req)
        self.assertFalse(report['passed'])
        self.assertFalse(report['candidate_rejections'])
        self.assertEqual(report['pending_entity_ids'],['kitchen__extraction__01'])
        self.assertEqual(report['pending_dependencies'][0]['parent_entity_ids'],['counter'])
        self.assertEqual(out['furniture'][-1]['candidate_record_ids'],[])

    def test_unqualified_cooktop_is_pending_not_hood_rejection(self):
        req=self.request();req['furniture'][1]['candidate_record_ids']=[]
        out,report=self.bind(req)
        self.assertFalse(report['candidate_rejections'])
        self.assertEqual(report['pending_dependencies'][0]['parent_entity_ids'],['stove'])

    def test_native_positions_use_cooktop_relative_heights(self):
        from functional_layout import augment
        from joint_layout import positions
        out,report=self.bind();hood=out['entities'][-1]
        hood.update(center_xy_m=[.5,2.],base_z_m=0.,yaw_deg=270.)
        augment(out['entities'],[])
        parent=dict(out['entities'][0],center_xy_m=[.5,2.],dimensions_m=[.8,2.,.9],base_z_m=0.,yaw_deg=270.,
                    canonical_front_axis='+Y',_original_center=[.5,2.],_original_contract_yaw=270.,contract_yaw_deg=270.)
        stove=dict(out['entities'][1],center_xy_m=[.5,2.],dimensions_m=[.6,.6,.1],base_z_m=.9)
        candidate=dict(asset_id='hood',dimensions_m=[.7,.4,.8],canonical_front_axis='+Y')
        room=dict(room_id='kitchen',bounds_m=[0.,0.,4.,4.]);plan=dict(rooms=[room],wall_height_m=3.)
        poses=positions(hood,candidate,room,plan,dict(counter=parent,stove=stove),out)
        self.assertTrue(poses)
        self.assertEqual(sorted({round(p['base_z_m'],3) for p in poses}),[1.6,1.7,1.8])

    def test_authored_surface_installation_is_rejected_without_rewriting_mirror(self):
        cases = [
            dict(support_relation='on_surface', layout_relation='on_surface'),
            dict(support_relation='on_surface'),
            dict(layout_relation='on_surface'),
            dict(layout_relation='on_top'),
            dict(layout_relation='surface_mounted'),
            dict(layout_relation='surface-supported'),
            dict(layout_relation='surface'),
            dict(layout_relation='on_surface; keep_authored_parent'),
        ]
        from source_support import support_mode
        for explicit in cases:
            with self.subTest(explicit=explicit):
                req=self.request('mirror');req['entities'][0].update(category='sink',role='sink')
                mirror=req['entities'][-1]
                mirror.update(supported_by_entity_id='counter',wall_anchor='W',**explicit)
                original=copy.deepcopy(mirror)
                self.assertEqual(support_mode(original),'surface')
                out,report=self.bind(req)
                self.assertFalse(report['passed'])
                self.assertEqual(report['candidate_rejections'][0]['reason'],'source_wall_mount_conflicts_with_explicit_installation')
                self.assertEqual(out['entities'][-1],original)
                self.assertEqual(support_mode(out['entities'][-1]),'surface')
                self.assertEqual(out['furniture'][-1]['candidate_record_ids'],[])


if __name__=='__main__':unittest.main()
