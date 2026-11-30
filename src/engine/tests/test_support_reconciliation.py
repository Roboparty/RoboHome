"""Finite precision repair must move actual meshes, never relax contact policy."""
import importlib.util
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'source/scripts/internal/scene_generation/real_assets/support_reconciliation.py'
sys.path.insert(0, str(HELPER.parent))
spec = importlib.util.spec_from_file_location('support_reconciliation', HELPER)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

try:
    import bpy
except ImportError:
    bpy = None


class PrecisionPolicyTests(unittest.TestCase):
    def test_float32_budget_is_not_contact_tolerance(self):
        self.assertEqual(module.float32_step(.85), 2.0 ** -24)
        self.assertEqual(module.float32_step(0.), 2.0 ** -149)
        self.assertLess(4 * module.float32_step(.85), module.CONTACT_TOLERANCE_M)

    def test_negative_gap_requires_real_upward_translation(self):
        delta = module.correction_step([-1.9e-7, -1.2e-7], .85, .017)
        self.assertGreater(delta, 1.9e-7)
        self.assertLessEqual(delta, 4 * module.float32_step(.85))
        self.assertEqual(module.correction_step([0., 3e-7], .85), 0.)

    def test_real_penetration_and_missing_contact_fail_closed(self):
        for gaps in ([-1e-6], [None], [], [math.nan], [1.00001e-5], [-1e-7, 1e-5]):
            with self.subTest(gaps=gaps), self.assertRaises(ValueError):
                module.correction_step(gaps, .85)


@unittest.skipUnless(bpy, 'Requires actual Blender; run explicitly with cached Blender')
class BlenderSupportTests(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def box(self, entity, low, high, z=0.):
        x0, y0, z0 = low
        x1, y1, z1 = high
        vertices = [(x0,y0,z0),(x1,y0,z0),(x1,y1,z0),(x0,y1,z0),
                    (x0,y0,z1),(x1,y0,z1),(x1,y1,z1),(x0,y1,z1)]
        faces = [(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
        mesh = bpy.data.meshes.new(entity)
        mesh.from_pydata(vertices, [], faces)
        obj = bpy.data.objects.new(entity, mesh)
        bpy.context.scene.collection.objects.link(obj)
        obj['entity_id'] = entity
        obj.location.z = z
        return obj

    def fixture(self, gap=-1.9e-7):
        # The importer bakes world coordinates into float32 vertex.co.
        self.box('rug', (-2.,-2.,0.), (2.,2.,.017648888751864433))
        self.box('sofa', (-1.,-1.,.017648888751864433+gap), (1.,1.,.85))
        self.box('cushion', (-.2,-.2,.85), (.2,.2,.95))
        entities = [dict(entity_id='rug', role='rug', base_z_m=0.),
            dict(entity_id='sofa', role='sofa', base_z_m=.017648888751864433+gap,
                 support_entity_id='rug', derived_support_relation={
                     'source':'actual_floor_cover_mesh_and_furniture_bottom_contacts',
                     'added_support_parent_entity_id':'rug'}),
            dict(entity_id='cushion', role='pillow', base_z_m=.85, support_entity_id='sofa')]
        measurements = [dict(entity_id=e['entity_id'], mesh_object_names=[e['entity_id']])
                        for e in entities]
        return entities, measurements

    def vertices(self):
        return {o.name: b''.join(struct.pack('3f', *v.co) for v in o.data.vertices)
                for o in bpy.data.objects if o.type == 'MESH'}

    def test_real_mesh_repair_descendants_idempotence_and_saved_roundtrip(self):
        entities, measurements = self.fixture()
        before = self.vertices()
        initial = module.measure_contact(bpy, measurements[1], measurements[0])
        self.assertLess(min(initial['gaps_m']), 0.)
        report = module.reconcile_floor_cover_supports(bpy, entities, measurements)
        self.assertEqual(len(report['corrections']), 1)
        correction = report['corrections'][0]
        self.assertEqual(set(correction['moved_entity_ids']), {'sofa', 'cushion'})
        self.assertEqual(self.vertices(), before)
        self.assertEqual(bpy.data.objects['sofa'].location.z, bpy.data.objects['cushion'].location.z)
        self.assertEqual(bpy.data.objects['rug'].location.z, 0.)
        self.assertEqual(bpy.data.objects['sofa'].scale[:], (1., 1., 1.))
        self.assertEqual(bpy.data.objects['sofa'].rotation_euler[:], (0., 0., 0.))
        self.assertGreater(measurements[1]['world_bbox_m'][0][2], entities[0]['base_z_m'])
        after = module.measure_contact(bpy, measurements[1], measurements[0])
        self.assertTrue(after['passed'])
        self.assertFalse(report['physical_qualified'])
        self.assertEqual(module.reconcile_floor_cover_supports(bpy, entities, measurements)['corrections'], [])
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'precision_contact.blend')
            bpy.ops.wm.save_as_mainfile(filepath=path, relative_remap=False)
            bpy.ops.wm.open_mainfile(filepath=path)
            reopened = module.measure_contact(bpy, measurements[1], measurements[0])
            self.assertTrue(reopened['passed'])
            self.assertEqual(reopened['gaps_m'], after['gaps_m'])
            self.assertEqual(self.vertices(), before)

    def test_deep_penetration_changes_nothing(self):
        entities, measurements = self.fixture(-1e-4)
        before = {o.name: o.matrix_world.copy() for o in bpy.data.objects}
        with self.assertRaisesRegex(ValueError, 'precision budget'):
            module.reconcile_floor_cover_supports(bpy, entities, measurements)
        for name, matrix in before.items():
            self.assertEqual(bpy.data.objects[name].matrix_world, matrix)

    def test_multimesh_pose_proof_cannot_omit_component(self):
        entities,measurements=self.fixture()
        extra=self.box('sofa_component',(-.1,-.1,.1),(.1,.1,.2))
        extra['entity_id']='sofa'
        measurements[1]['mesh_object_names'].append(extra.name)
        report=module.reconcile_floor_cover_supports(bpy,entities,measurements)
        correction=report['corrections'][0]
        measured={m['entity_id']:m for m in measurements}
        module.verify_object_inventory(bpy,measured,correction)
        del correction['object_readbacks'][extra.name]
        self.assertIn('sofa',{p['entity_id'] for p in correction['object_readbacks'].values()})
        with self.assertRaisesRegex(ValueError,'derived_actual_object_inventory'):
            module.verify_object_inventory(bpy,measured,correction)

    def test_support_hole_is_not_filled_or_accepted(self):
        entities, measurements = self.fixture()
        bpy.data.objects['rug'].location.x = 10.
        bpy.context.view_layer.update()
        with self.assertRaisesRegex(ValueError, 'missing'):
            module.reconcile_floor_cover_supports(bpy, entities, measurements)
        self.assertEqual(bpy.data.objects['sofa'].location.z, 0.)

    def test_nonconvergent_move_rolls_back_entire_batch(self):
        entities, measurements = self.fixture()
        original = module.measure_contact
        initial = original(bpy, measurements[1], measurements[0])
        module.measure_contact = lambda *args: initial
        try:
            with self.assertRaisesRegex(ValueError, 'converge|precision budget'):
                module.reconcile_floor_cover_supports(bpy, entities, measurements)
        finally:
            module.measure_contact = original
        self.assertEqual(bpy.data.objects['sofa'].location.z, 0.)
        self.assertEqual(bpy.data.objects['cushion'].location.z, 0.)

    def test_unrelated_support_is_not_repositioned(self):
        entities, measurements = self.fixture(-1e-4)
        entities[1].pop('derived_support_relation')
        report = module.reconcile_floor_cover_supports(bpy, entities, measurements)
        self.assertEqual(report['corrections'], [])
        self.assertEqual(bpy.data.objects['sofa'].location.z, 0.)

    def test_wall_fixed_descendant_and_cycle_fail_closed(self):
        entities, measurements = self.fixture()
        entities[2]['wall_anchor'] = 'W'
        entities[2]['layout_relation'] = 'wall_mounted'
        with self.assertRaisesRegex(ValueError, 'fixed|unsupported'):
            module.reconcile_floor_cover_supports(bpy, entities, measurements)
        self.assertEqual(bpy.data.objects['sofa'].location.z, 0.)
        entities[2].pop('wall_anchor')
        entities[0]['support_entity_id'] = 'cushion'
        with self.assertRaisesRegex(ValueError, 'cycle'):
            module.reconcile_floor_cover_supports(bpy, entities, measurements)

    def test_layout_wall_anchor_is_not_a_wall_mount(self):
        entities, measurements = self.fixture()
        entities[1]['wall_anchor'] = 'W'
        entities[1]['layout_relation'] = 'sofa_faces_solid_wall_media_console'
        self.assertTrue(module.reconcile_floor_cover_supports(bpy, entities, measurements)['corrections'])

    def test_native_supported_by_alias_and_transitive_child_move_together(self):
        entities, measurements = self.fixture()
        entities[2]['supported_by_entity_id'] = entities[2].pop('support_entity_id')
        self.box('prop', (-.1,-.1,.95), (.1,.1,1.))
        entities.append(dict(entity_id='prop', role='book', base_z_m=.95, parent_entity_id='cushion'))
        measurements.append(dict(entity_id='prop', mesh_object_names=['prop']))
        report = module.reconcile_floor_cover_supports(bpy, entities, measurements)
        self.assertEqual(set(report['corrections'][0]['moved_entity_ids']), {'sofa', 'cushion', 'prop'})
        self.assertEqual(bpy.data.objects['prop'].location.z, bpy.data.objects['sofa'].location.z)

    def test_conflicting_parent_aliases_are_rejected_without_movement(self):
        entities, measurements = self.fixture()
        entities[2]['supported_by_entity_id'] = 'rug'
        with self.assertRaisesRegex(ValueError, 'support parent'):
            module.reconcile_floor_cover_supports(bpy, entities, measurements)
        self.assertEqual(bpy.data.objects['sofa'].location.z, 0.)

    def test_actual_pose_bounds_support_plane_and_child_receipt_stay_in_sync(self):
        entities, measurements = self.fixture()
        original_base = entities[1]['base_z_m']
        measurements[1]['support_plane_world_z_m'] = max(v.co.z for v in bpy.data.objects['sofa'].data.vertices)
        measurements[1]['support_plane_evidence'] = {'height_m': measurements[1]['support_plane_world_z_m'],
            'bbox_m': [[-1.,-1.,measurements[1]['support_plane_world_z_m']],
                       [1.,1.,measurements[1]['support_plane_world_z_m']]]}
        entities[2]['selected_support_surface'] = {'surface_z_world_m': .85,
            'surface_z_parent_m': .85, 'contact_measurement': {'base_z_world_m': .85}}
        report = module.reconcile_floor_cover_supports(bpy, entities, measurements)
        delta = report['corrections'][0]['applied_world_z_translation_m']
        self.assertEqual(entities[1]['base_z_m'], original_base + delta)
        self.assertEqual(entities[2]['base_z_m'], .85 + delta)
        self.assertEqual(entities[2]['selected_support_surface']['surface_z_world_m'], .85 + delta)
        self.assertEqual(entities[2]['selected_support_surface']['surface_z_parent_m'], .85)
        self.assertEqual(entities[2]['selected_support_surface']['contact_measurement'], {'base_z_world_m': .85})
        world_top = max((bpy.data.objects['sofa'].matrix_world @ v.co).z
                        for v in bpy.data.objects['sofa'].data.vertices)
        self.assertEqual(measurements[1]['support_plane_world_z_m'], world_top)
        self.assertEqual(measurements[1]['support_plane_evidence']['bbox_m'][0][2], world_top)
        for entity, measurement in zip(entities[1:], measurements[1:]):
            self.assertEqual(entity['world_bbox_m'], measurement['world_bbox_m'])
            self.assertEqual(entity['base_z_m'], measurement['base_z_m'])
            self.assertEqual(measurement['world_min_z_m'], measurement['world_bbox_m'][0][2])
            self.assertEqual(measurement['world_max_z_m'], measurement['world_bbox_m'][1][2])


if __name__ == '__main__':
    unittest.main(argv=['support_reconciliation'], verbosity=2)
