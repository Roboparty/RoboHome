
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import hashlib
import importlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
IDENTITY = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
Y_TO_Z = [1,0,0,0,0,0,-1,0,0,1,0,0,0,0,0,1]


def record(asset_id='cabinet', **changes):
    value = {'asset_id':asset_id, 'canonical_path':_fixture_path('assets/'+asset_id+'.usd'),
             'category':'cabinet', 'canonical_role':'cabinet', 'description':'storage cabinet',
             'dimensions_m':[1,.5,2], 'functional_slots':['cabinet_general'], 'function_tags':['storage'],
             'canonical_transform':IDENTITY, 'canonical_transform_scope':'offline_measurement_preview_only',
             'units_and_up_axis':{'up_axis':'Z','meters_per_unit':1},
             'direction_annotation':{'front_axis':'-Y','axis_frame':'right_handed_Z_up_X_preserved'},
             'annotation_status':{'semantic':'candidate','function':'candidate','dimensions':'measured_unverified','direction':'candidate'},
             'annotation_source':{'row_sha256':'a'*64}, 'generation_eligible':False,
             'field_values':{'coordinate_transform':{'source_to_offline_canonical':IDENTITY}}}
    value.update(changes)
    return value


class AnnotationRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((ROOT/'annotation_retrieval.py').is_file(), 'annotation retrieval implementation is missing')
        self.module = importlib.import_module('annotation_retrieval')

    def index(self, root, records):
        path = root/'index.sqlite3'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE annotations (asset_id TEXT PRIMARY KEY, core_complete INTEGER, record_json TEXT)')
            db.execute('CREATE VIEW completed_annotations AS SELECT * FROM annotations WHERE core_complete=1')
            for item in records:
                db.execute('INSERT INTO annotations VALUES (?,?,?)', (item['asset_id'],1,json.dumps(item)))
        return path

    def test_all_generated_records_are_searchable_without_active_or_confirmed_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=self.index(Path(tmp),[record('candidate'),record('invalid',dimensions_m=None)])
            before=hashlib.sha256(path.read_bytes()).hexdigest()
            reader=self.module.AnnotationIndex(path)
            self.assertEqual(reader.count(),2)
            self.assertEqual({r['asset_id'] for r in reader.search('cabinet')},{'candidate','invalid'})
            self.assertEqual(reader.get('candidate')['annotation_status']['direction'],'candidate')
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),before)

    def test_measured_dimensions_rank_candidates_for_requested_space(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=self.index(Path(tmp),[record('large',dimensions_m=[5,3,4]),record('fits',dimensions_m=[1,.5,2])])
            rows=self.module.AnnotationIndex(path).search('cabinet',dimensions_m=[1,.5,2])
            self.assertEqual(rows[0]['asset_id'],'fits')
            self.assertIn('dimension_fit',rows[0]['retrieval_score_components'])

    def test_native_y_up_axis_uses_existing_transform(self):
        item=record(canonical_path=_fixture_path('assets/item.glb'),canonical_transform=Y_TO_Z,
                    units_and_up_axis={'up_axis':'Y','meters_per_unit':1},
                    direction_annotation={'front_axis':'+Z','axis_frame':'native_GLTF_Y_up_world'},
                    field_values={'coordinate_transform':{'source_to_offline_canonical':Y_TO_Z}})
        result=self.module.build_candidate(item)
        self.assertEqual(result['canonical_front_axis'],'-Y')
        self.assertEqual(result['canonical_transform'],Y_TO_Z)
        self.assertFalse(result['annotation_replacement_blockers'])
        self.assertEqual(result['annotation_status']['direction'],'candidate')

    def test_imported_frame_direction_is_not_rotated_twice(self):
        item=record(canonical_path=_fixture_path('assets/item.glb'),canonical_transform=Y_TO_Z,
                    units_and_up_axis={'up_axis':'Y','meters_per_unit':1},
                    direction_annotation={'render_front_axis':'-Y','axis_frame':'Blender_imported_world_Z_up'},
                    field_values={'coordinate_transform':{'source_to_offline_canonical':Y_TO_Z}})
        result=self.module.build_candidate(item)
        self.assertEqual(result['canonical_front_axis'],'-Y')
        self.assertEqual(result['canonical_transform'],Y_TO_Z)

    def test_unknown_axis_stays_searchable_but_cannot_silently_become_y_front(self):
        result=self.module.build_candidate(record(direction_annotation={'front_axis':'AMBIGUOUS','orientation_policy':'not_applicable','axis_frame':'registry_declared_frame_not_verified'}))
        self.assertIsNone(result['canonical_front_axis'])
        self.assertIn('placement_direction_unresolved',result['annotation_replacement_blockers'])

    def test_explicit_symmetric_strategy_is_a_reference_not_confirmed_front(self):
        result=self.module.build_candidate(record(direction_annotation={'orientation_policy':'symmetric','axis_frame':'right_handed_Z_up_X_preserved'}))
        self.assertEqual(result['canonical_front_axis'],'+Y')
        self.assertTrue(result['annotation_import_contract']['yaw_reference_only'])
        self.assertEqual(result['annotation_status']['direction'],'candidate')

    def test_screen_axis_is_used_for_television_slot(self):
        result=self.module.build_candidate(record(category='television',canonical_role='television',functional_slots=['television'],
            direction_annotation={'front_axis':'+X','screen_front_axis':'-Y','axis_frame':'right_handed_Z_up_X_preserved'}),role='television')
        self.assertEqual(result['canonical_front_axis'],'-Y')
        self.assertEqual(result['annotation_import_contract']['orientation_field'],'screen_front_axis')

    def test_existing_derivative_and_geometry_evidence_survive_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=self.index(root,[record('cabinet')])
            old={'asset_id':'cabinet','canonical_path':_fixture_path('assets/cabinet.usd'),'runtime_path':_fixture_path('cache/cabinet.glb'),
                 'canonical_transform':Y_TO_Z,'canonical_front_axis':'-Y','source_derivation_provenance':{'preserved':True},
                 'dimensions_m':[1,.5,2], 'category':'cabinet'}
            rows,report=self.module.merge_candidates([old],path,root/'cache')
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['runtime_path'],old['runtime_path'])
            self.assertEqual(rows[0]['canonical_transform'],Y_TO_Z)
            self.assertEqual(rows[0]['source_derivation_provenance'],old['source_derivation_provenance'])
            self.assertEqual(rows[0]['annotation_status']['direction'],'candidate')
            _,warm=self.module.merge_candidates([old],path,root/'cache')
            self.assertTrue(warm['cache_hit'])

    def test_known_conflicting_semantic_field_is_not_a_matching_reference(self):
        result=self.module.build_candidate(record(annotation_status={'semantic':'blocked','function':'candidate','direction':'candidate'}))
        self.assertNotIn('semantic',result['annotation_role_sources'])

    def test_replacement_skips_unresolved_candidate_instead_of_stopping_pool(self):
        import bind_fixed_layout as binding
        entity={'entity_id':'cabinet_slot','role':'cabinet','dimensions_m':[1,.5,2], 'center_xy_m':[0,0],'base_z_m':0,'yaw_deg':0}
        unresolved={'asset_id':'unknown','canonical_path':'unknown.usd','category':'cabinet','dimensions_m':[1,.5,2],
                    'canonical_front_axis':None,'annotation_replacement_blockers':['placement_direction_unresolved']}
        valid={'asset_id':'usable','canonical_path':'usable.usd','category':'cabinet','dimensions_m':[1,.5,2],'canonical_front_axis':'-Y'}
        candidate,_,_,rejected=binding.choose_candidate(entity,[unresolved,valid])
        self.assertEqual(candidate['asset_id'],'usable')
        self.assertTrue(any(row['asset_id']=='unknown' and row['reason']=='placement_direction_unresolved' for row in rejected))

    def test_configuration_declares_annotation_index_to_subprocesses(self):
        import runtime_configuration as config
        import stable_pipeline
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/'config.json'
            path.write_text(json.dumps({'annotation_index':'generated.sqlite3'}))
            settings=config.load_configuration(path,root)
            self.assertEqual(settings['annotation_index'],str((root/'generated.sqlite3').resolve()))
            self.assertEqual(stable_pipeline.child_environment(settings,root)['RHG_ANNOTATION_INDEX'],settings['annotation_index'])

    def test_trace_adapter_preserves_explicit_transform_and_original_states(self):
        sys.path.insert(0,str(ROOT.parent))
        import rhg_room_conditioned_slot_adapter_v16_21 as adapter
        item=record('trace',canonical_transform=Y_TO_Z)
        item.update(canonical_role='cabinet',canonical_front_axis='-Y')
        value=adapter.normalize_retrieval_asset('custom_cabinet',item)
        self.assertEqual(value['canonical_transform'],Y_TO_Z)
        self.assertEqual(value['canonical_front_axis'],'-Y')
        self.assertEqual(value['annotation_status'],item['annotation_status'])

    def test_trace_adapter_rejects_unresolved_annotation_direction(self):
        sys.path.insert(0,str(ROOT.parent))
        import rhg_room_conditioned_slot_adapter_v16_21 as adapter
        with self.assertRaisesRegex(ValueError,'direction'):
            adapter.normalize_retrieval_asset('custom_cabinet',record(direction_annotation={'front_axis':'AMBIGUOUS'}))

    def test_usd_y_up_uses_residual_transform_after_builtin_import_normalization(self):
        result=self.module.build_candidate(record(canonical_transform=Y_TO_Z,
            units_and_up_axis={'up_axis':'Y','meters_per_unit':1},
            direction_annotation={'front_axis':'+Z','axis_frame':'native_canonical_file_world_coordinates'},
            field_values={'coordinate_transform':{'source_to_offline_canonical':Y_TO_Z}}))
        self.assertEqual(result['canonical_front_axis'],'-Y')
        self.assertEqual(result['canonical_transform'],IDENTITY)
        self.assertEqual(result['annotation_import_contract']['source_to_canonical'],Y_TO_Z)

    def test_usd_metric_conversion_is_applied_once(self):
        centimeters=list(IDENTITY)
        for key in (0,5,10):
            centimeters[key]=.01
        result=self.module.build_candidate(record(canonical_transform=centimeters,
            units_and_up_axis={'up_axis':'Z','meters_per_unit':.01},
            field_values={'coordinate_transform':{'source_to_offline_canonical':centimeters}}))
        for actual,expected in zip(result['canonical_transform'],IDENTITY):
            self.assertAlmostEqual(actual,expected)
        self.assertEqual(result['annotation_import_contract']['source_to_canonical'],centimeters)

    def test_function_and_description_filters_use_existing_candidate_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=self.index(Path(tmp),[record('drawer',description='cabinet with three drawers'),
                record('shelf',description='open shelf',function_tags=['display'])])
            rows=self.module.AnnotationIndex(path).search('cabinet',function_tags=['storage'],text='drawers')
            self.assertEqual([row['asset_id'] for row in rows],['drawer'])

    def test_bed_head_axis_is_converted_to_legacy_foot_front_contract(self):
        import bind_fixed_layout as binding
        item=record(category='bed',canonical_role='bed',functional_slots=['bed'],
            direction_annotation={'head_axis':'+Y','front_axis':'-Y','axis_frame':'right_handed_Z_up_X_preserved'})
        result=self.module.build_candidate(item,role='bed')
        self.assertEqual(result['canonical_front_axis'],'-Y')
        self.assertEqual(result['annotation_import_contract']['orientation_field'],'head_axis')
        self.assertEqual(result['annotation_import_contract']['orientation_mapping'],'head_axis_negated_to_bed_foot_front')
        import math
        yaw=binding.asset_yaw(90,result['canonical_front_axis'])
        yaw=(yaw+360)%360-180
        self.assertAlmostEqual(math.sin(math.radians(yaw+90)),0,places=6)
        self.assertAlmostEqual(math.cos(math.radians(yaw+90)),-1,places=6)

    def test_usd_residual_transform_preserves_authored_translation(self):
        transform=list(IDENTITY)
        transform[3:4]=[2]
        transform[7]=3
        transform[11]=4
        result=self.module.build_candidate(record(field_values={'coordinate_transform':{'source_to_offline_canonical':transform}}))
        self.assertEqual(result['canonical_transform'],transform)

    def test_trace_skips_unresolved_annotation_and_preserves_other_slots(self):
        sys.path.insert(0,str(ROOT.parent))
        import rhg_room_conditioned_slot_adapter_v16_21 as adapter
        valid=record('valid',canonical_front_axis='-Y')
        index=adapter.build_slot_override_index({'selected_assets':{'custom_cabinet':valid,
            'bad_cabinet':record('unknown',direction_annotation={'front_axis':'AMBIGUOUS'})}})
        self.assertEqual(index['selected_count'],1)
        self.assertEqual(index['invalid_source_slots'],['bad_cabinet'])
        self.assertIn('direction',index['invalid_source_slot_reasons']['bad_cabinet'])

    def test_json_evidence_hash_detects_same_stat_content_change(self):
        from unittest.mock import patch
        import annotation_overlay as overlay
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'acceptance.json'
            path.write_bytes(b'{"closed":true }')
            with patch.object(overlay,'_stat',return_value=[1,2,15,4,5]):
                before=overlay._hash(path)
                path.write_bytes(b'{"closed":false}')
                after=overlay._hash(path)
            self.assertNotEqual(before,after)
            self.assertEqual(after,hashlib.sha256(path.read_bytes()).hexdigest())

    def test_existing_pool_unknown_axis_also_skips_to_next_candidate(self):
        import bind_fixed_layout as binding
        slot={'entity_id':'cabinet','role':'cabinet','dimensions_m':[1,.5,2],
              'center_xy_m':[0,0],'base_z_m':0,'yaw_deg':0}
        base={'category':'cabinet','canonical_path':_fixture_path('legacy.usd'),'dimensions_m':[1,.5,2]}
        unknown=dict(base,asset_id='unknown',canonical_front_axis='AMBIGUOUS')
        known=dict(base,asset_id='known',canonical_front_axis='-Y')
        selected,_,_,rejected=binding.choose_candidate(slot,[unknown,known])
        self.assertEqual(selected['asset_id'],'known')
        self.assertEqual(rejected[0]['reason'],'placement_direction_unresolved')


if __name__ == '__main__':
    unittest.main()
