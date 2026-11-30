import copy
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = (Path(__file__).resolve().parents[1] / 'src')
sys.path.insert(0, str(ROOT/'engine'))
from material_plan import audit_material_plan


class ContinuousFloorAuditTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('material_fixtures', ROOT/'engine/tests/test_material_plan.py')
        module = importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        self.fixture = module.MaterialPlanTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.temp.cleanup)
        self.structural = copy.deepcopy(self.fixture.structural)
        self.structural.update(floor_geometry_schema='rhg.continuous-room-partitioned-floor.v1',
                               floor_region_room_ids=['living', 'bath'])
        for row in self.structural['assignments']:
            if row['role'] in ('floor_dry', 'floor_wet'):
                row.update(object_name='floor__whole_house', object_material_slot_count=3,
                           material_slot_index=self.structural['floor_region_room_ids'].index(row['room_id'])+1)

    def audit(self):
        return audit_material_plan(self.fixture.compile(), self.structural, self.fixture.root)

    def test_native_continuous_floor_uses_verified_room_slot_partition(self):
        report=self.audit()
        self.assertTrue(report['passed'], report)

    def test_swapped_slots_or_unknown_floor_regions_cannot_pass(self):
        self.structural['assignments'][-1]['material_slot_index']=1
        self.assertFalse(self.audit()['passed'])
        self.structural['assignments'][-1]['material_slot_index']=2
        self.structural['floor_region_room_ids']=['living', 'other']
        self.assertFalse(self.audit()['passed'])

    def test_continuous_object_name_alone_cannot_enable_new_contract(self):
        self.structural.pop('floor_geometry_schema')
        self.assertFalse(self.audit()['passed'])


class NativeSemanticRefinementTests(unittest.TestCase):
    def setUp(self):
        from room_program import _binding_transition_fields
        self.transition=_binding_transition_fields
        self.slot=dict(entity_id='lamp',room_id='living',role='lamp',category='lamp',
                       procedural_kind='lamp',asset_id='request:unbound')
        self.bound=dict(entity_id='lamp',room_id='living',role='lamp',category='table_lamp',
                        binding_semantic_key='lamp',asset_id='source_lamp',asset_sha256='a'*64,
                        runtime_sha256='b'*64,canonical_path='/model.glb',runtime_path='/model.glb',
                        dimensions_m=[.5,.5,.8],source_dimensions_m=[.5,.5,.8],uniform_scale=1)
        self.manifest=dict(fixed_layout_real_asset_binding=dict(binding_phase='final',
            final_binding_passed=True,uniform_scale_only=True,preserve_source_materials=True))

    def test_generic_lamp_can_be_refined_to_native_table_lamp(self):
        self.assertIn('category', self.transition(self.slot,self.bound,self.manifest))

    def test_authored_lamp_subtype_cannot_be_replaced_by_another_subtype(self):
        self.slot['category']='floor_lamp'
        self.assertNotIn('category', self.transition(self.slot,self.bound,self.manifest))

    def test_unbound_or_unrelated_category_still_rejects(self):
        self.bound['category']='chair'
        self.assertEqual(self.transition(self.slot,self.bound,self.manifest), ())
        self.bound['category']='table_lamp';self.manifest['fixed_layout_real_asset_binding']['final_binding_passed']=False
        self.assertEqual(self.transition(self.slot,self.bound,self.manifest), ())


if __name__=='__main__':unittest.main()
