"""Native aperture depth, preserved solids, and physical floor connections."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import unittest

CODE = Path(__file__).resolve().parents[1]/'source/scripts/internal/scene_generation'
sys.path[:0] = [str(CODE), str(CODE/'real_assets')]


@unittest.skipUnless(importlib.util.find_spec('bpy'), 'Run inside Blender for actual mesh tests')
class DoorwayProjectionTests(unittest.TestCase):
    def setUp(self):
        import bpy
        self.bpy = bpy
        bpy.ops.object.select_all(action='SELECT')
        bpy.ops.object.delete(use_global=False)

    def cube(self, name, low, high):
        self.bpy.ops.mesh.primitive_cube_add(size=1, location=[(a+b)/2 for a,b in zip(low,high)])
        obj = self.bpy.context.object; obj.name = name
        obj.dimensions = [b-a for a,b in zip(low,high)]
        self.bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        return obj

    def fixture(self, orientation='H'):
        def xy(x,y,z):
            return (x,y,z) if orientation == 'H' else (y,x,z)
        for name,low,high in (
            ('wall__interior_left', (2.721,7.615,0), (2.860,7.815,3)),
            ('wall__interior_right', (3.860,7.615,0), (3.999,7.815,3)),
            ('wall__exterior_upper', (2.223,7.864,0), (2.921,8.064,3)),
            ('wall__exterior_lower', (3.799,7.366,0), (4.497,7.566,3)),
            ('wall__unrelated', (10,10,0), (11,10.2,3)),
            ('threshold__test', (2.860,7.550,0), (3.860,7.880,.036))):
            self.cube(name, xy(*low), xy(*high))
        bounds = [[.083,7.964,3.899,12.692],[2.821,2.538,6.471,7.466]]
        if orientation == 'V':
            bounds = [[v[1],v[0],v[3],v[2]] for v in bounds]
        return dict(wall_thickness_m=.2, rooms=[dict(room_id=rid,bounds_m=b) for rid,b in zip(('master','living'),bounds)],
                    doors=[dict(door_id='test',room_ids=['master','living'],wall_orientation=orientation,
                                wall_line_m=7.715,door_interval_m=[2.86,3.86],door_height_m=2.4,door_width_m=1.)])

    def test_restore_original_aperture_across_actual_reveal_without_removing_above_lintel(self):
        from doorway_projection import restore_doorway_projections, measure_connection
        from mathutils import Vector
        for orientation in ('H','V'):
            with self.subTest(orientation=orientation):
                self.setUp(); plan = self.fixture(orientation); original = copy.deepcopy(plan)
                unrelated = [tuple(v.co) for v in self.bpy.data.objects['wall__unrelated'].data.vertices]
                report = restore_doorway_projections(self.bpy,plan)
                measured = measure_connection(self.bpy,plan,plan['doors'][0])
                self.assertTrue(measured['passed'], measured)
                self.assertAlmostEqual(measured['normal_interval_m'][1]-measured['normal_interval_m'][0],.698, places=6)
                self.assertGreaterEqual(len(measured['depth_slices']),7)
                self.assertTrue(all(abs(s['actual_clear_width_m']-1) < 1e-5 for s in measured['depth_slices'] if s['has_wall_jambs']))
                self.assertEqual(plan, original)
                self.assertEqual(unrelated,[tuple(v.co) for v in self.bpy.data.objects['wall__unrelated'].data.vertices])
                axis = 0 if orientation == 'H' else 1
                for name,x,y in [('wall__exterior_upper',2.90,7.95),('wall__exterior_lower',3.82,7.45)]:
                    obj = self.bpy.data.objects[name]
                    for z,expected in ((1.2,False),(2.6,True)):
                        origin = Vector((x,y,z) if axis == 0 else (y,x,z))
                        direction = Vector((1,0,0) if axis == 0 else (0,1,0))
                        from verify_door_sweep import mesh_record, _inside
                        obj.data.calc_loop_triangles()
                        record=mesh_record(name,[obj.matrix_world@v.co for v in obj.data.vertices],[tuple(t.vertices) for t in obj.data.loop_triangles])
                        # The known outside/inside probes avoid any collision tolerances.
                        hit = obj.ray_cast(obj.matrix_world.inverted()@origin, direction)[0]
                        if z == 2.6:
                            self.assertTrue(hit)
                        self.assertEqual(_inside(origin,record), expected)
                self.assertEqual(len(report['wall_corrections']),1)

    def test_old_central_slices_pass_while_true_connection_is_blocked(self):
        from doorway_projection import measure_connection
        from shell_opening_geometry import measure_blender_opening
        plan = self.fixture()
        old=measure_blender_opening(self.bpy,dict(orient='H',const=7.715,lo=2.86,hi=3.86,height=2.4),.2)
        self.assertTrue(old['passed'])
        self.assertFalse(measure_connection(self.bpy,plan,plan['doors'][0])['passed'])

    def test_low_trim_intrusion_is_measured_and_restored(self):
        from doorway_projection import restore_doorway_projections, measure_connection
        plan=self.fixture()
        restore_doorway_projections(self.bpy,plan)
        self.cube('wall__trim__baseboard',(2.7,7.86,.04),(2.95,8.06,.16))
        self.bpy.context.view_layer.update()
        self.assertFalse(measure_connection(self.bpy,plan,plan['doors'][0])['passed'])
        self.assertTrue(restore_doorway_projections(self.bpy,plan)['wall_corrections'])
        self.assertTrue(measure_connection(self.bpy,plan,plan['doors'][0])['passed'])

    def test_structural_soffit_inside_original_head_height_is_blocked_then_cut(self):
        from doorway_projection import restore_doorway_projections, measure_connection
        plan=self.fixture()
        restore_doorway_projections(self.bpy,plan)
        self.cube('wall__door_lintel__test__structural_soffit_shadow',
                  (2.775,7.597,2.364),(3.945,7.833,2.4))
        self.bpy.context.view_layer.update()
        self.assertFalse(measure_connection(self.bpy,plan,plan['doors'][0])['passed'])
        report=restore_doorway_projections(self.bpy,plan)
        self.assertTrue(report['wall_corrections'])
        self.assertTrue(measure_connection(self.bpy,plan,plan['doors'][0])['passed'])

    def test_entry_soffit_full_actual_depth_is_measured_and_cleared(self):
        from doorway_projection import restore_doorway_projections, measure_connection
        from shell_opening_geometry import measure_blender_opening
        plan=self.fixture()
        plan['rooms']=[]; plan['doors'][0]['room_ids']=[]
        for name in ('wall__exterior_upper','wall__exterior_lower'):
            self.bpy.data.objects.remove(self.bpy.data.objects[name],do_unlink=True)
        self.cube('wall__door_lintel__test__structural_soffit_shadow',
                  (2.775,7.597,2.364),(3.945,7.833,2.4))
        report=restore_doorway_projections(self.bpy,plan)
        measured=measure_connection(self.bpy,plan,plan['doors'][0])
        self.assertAlmostEqual(measured['normal_interval_m'][1]-measured['normal_interval_m'][0],.236,places=5)
        for depth in (7.605,7.825):
            actual=measure_blender_opening(self.bpy,dict(orient='H',const=depth,lo=2.86,hi=3.86,height=2.4,slice_z_m=2.382),.00002)
            self.assertFalse(actual['blocking_walls'],actual)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]],verbosity=2)
