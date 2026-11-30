"""Real Blender meshes: installation, rigid ownership, and unclipped motion."""
import importlib.util
import copy
import math
from pathlib import Path
import sys
import unittest

CODE = Path(__file__).resolve().parents[1] / 'source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(CODE))
sys.path.insert(0, str(CODE.parent))


@unittest.skipUnless(importlib.util.find_spec('bpy'), 'Run inside Blender for actual mesh tests')
class DoorInstallationTests(unittest.TestCase):
    def setUp(self):
        import bpy
        self.bpy = bpy
        bpy.ops.object.select_all(action='SELECT')
        bpy.ops.object.delete(use_global=False)

    def cube(self, name, center, dimensions, did=None):
        self.bpy.ops.mesh.primitive_cube_add(size=1, location=center)
        obj = self.bpy.context.object
        obj.name = name
        obj.dimensions = dimensions
        self.bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        if did:
            obj['portal_id'] = did
        return obj

    def fixture(self, orientation='H', hinge_sign=1, swing_sign=1):
        from mathutils import Vector
        axis = 0 if orientation == 'H' else 1
        closed = Vector((0., 0., 0.)); closed[axis] = hinge_sign
        opened = Vector((-closed.y, closed.x, 0.)) * swing_sign
        hinge = Vector((0., 0., 0.))
        if hinge_sign < 0:
            hinge[axis] = 1.
        def world(r, t, z):
            return hinge + closed*r + opened*t + Vector((0., 0., z))
        def dims(radial, normal, vertical, direction=closed):
            return [abs(direction.x)*radial + abs(direction.y)*normal,
                    abs(direction.y)*radial + abs(direction.x)*normal, vertical]
        did = 'fixture'
        leaf = self.cube('door_leaf__'+did, world(0, .5, 1.2), dims(1., .045, 2.4, opened), did)
        leaf['hinge_xy_m'] = list(hinge[:2])
        self.cube('wall__jamb_left', world(-.5, 0, 1.2), dims(1., .2, 2.4))
        self.cube('wall__jamb_right', world(1.5, 0, 1.2), dims(1., .2, 2.4))
        self.cube('wall__door_lintel__fixture__structural_soffit_shadow', world(.5, 0, 2.382), dims(1.17, .236, .036))
        self.bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=.020, depth=2.3, location=world(0, 0, 1.15))
        pin = self.bpy.context.object; pin.name = 'door_hinge_pin__fixture'; pin['portal_id'] = did
        for i, z in enumerate((.432, 1.2, 1.968)):
            self.cube('door_hinge_plate__fixture__'+str(i), world(0, 0, z), dims(.115, .035, .055), did)
            self.cube('door_leaf_hinge_strap__fixture__'+str(i), world(0, .065, z), dims(.120, .030, .045), did)
            self.cube('door_hinge_continuous_bridge__fixture__'+str(i), world(0, .0325, z), dims(.032, .110, .032), did)
        handle = self.cube('door_handle__fixture', world(0, .88, 1.008), dims(.030, .052, .040, opened), did)
        door = dict(door_id=did, wall_orientation=orientation, wall_line_m=0., door_interval_m=[0., 1.],
                    door_width_m=1., door_height_m=2.4)
        self.bpy.context.view_layer.update()
        return dict(doors=[door]), leaf, handle, closed, opened

    def apply(self, plan):
        import door_kinematics
        return door_kinematics.apply(self.bpy, plan)

    def test_frame_spans_real_reveal_after_original_aperture_restoration(self):
        from doorway_projection import restore_doorway_projections
        plan, leaf, _, _, _ = self.fixture()
        plan['wall_thickness_m'] = .2
        plan['rooms'] = [dict(room_id='master',bounds_m=[-1,.249,1.1,3]),
                         dict(room_id='living',bounds_m=[-.1,-3,2,-.249])]
        plan['doors'][0]['room_ids'] = ['master','living']
        self.cube('wall__exterior_upper',(-.3,.249,1.5),(.722,.2,3))
        self.cube('wall__exterior_lower',(1.3,-.249,1.5),(.722,.2,3))
        self.bpy.context.view_layer.update()
        restore_doorway_projections(self.bpy,plan)
        record = self.apply(plan)['doors'][0]
        self.assertAlmostEqual(record['original_authored_leaf_dimensions_m']['radial_width'],1.,places=5)
        self.assertAlmostEqual(record['installed_leaf_dimensions_m']['radial_width'],.988,places=5)
        self.assertTrue(record['leaf_dimensions_changed_for_procedural_clearance_fitting'])
        self.assertIn('between orientation candidates',record['orientation_repair']['dimension_preservation_scope'])
        self.assertAlmostEqual(record['hinge_xyz_m'][1],.364,places=5)
        frame = [p for name in record['frame_objects'] for p in self.points(self.bpy.data.objects[name])]
        self.assertAlmostEqual(min(p.y for p in frame),-.354,places=5)
        self.assertAlmostEqual(max(p.y for p in frame),.354,places=5)
        self.assertTrue(record['orientation_repair']['candidates'][0]['passed'])
        self.assertEqual(record['orientation_repair']['candidates'][0]['tested_angles'],91)

    def points(self, obj):
        return [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]

    def test_closed_leaf_installation_gaps_are_positive_and_at_most_ten_mm(self):
        for orientation in ('H', 'V'):
            for hinge_sign in (-1, 1):
                for swing_sign in (-1, 1):
                    with self.subTest(orientation=orientation, hinge_sign=hinge_sign, swing_sign=swing_sign):
                        self.setUp()
                        plan, leaf, _, closed, _ = self.fixture(orientation, hinge_sign, swing_sign)
                        self.apply(plan)
                        rig = leaf.parent
                        rig.rotation_euler.z = math.atan2(closed.y, closed.x)
                        self.bpy.context.view_layer.update()
                        points = self.points(leaf); axis = 0 if orientation == 'H' else 1
                        gaps = [min(v[axis] for v in points), 1-max(v[axis] for v in points),
                                min(v.z for v in points), 2.364-max(v.z for v in points)]
                        for gap in gaps:
                            self.assertGreaterEqual(gap, -1e-6)
                            self.assertLessEqual(gap, .010001)

    def test_fixed_hardware_has_fixed_opening_owner_and_moving_half_stays_rigid(self):
        plan, leaf, handle, _, _ = self.fixture()
        self.apply(plan)
        fixed = self.bpy.data.objects['door_hinge_plate__fixture__0']
        pin = self.bpy.data.objects['door_hinge_pin__fixture']
        bridge = self.bpy.data.objects['door_hinge_continuous_bridge__fixture__0']
        strap = self.bpy.data.objects['door_leaf_hinge_strap__fixture__0']
        self.assertIsNotNone(fixed.parent)
        self.assertEqual(fixed.parent, pin.parent)
        self.assertEqual(fixed.parent, bridge.parent)
        self.assertNotEqual(fixed.parent, leaf.parent)
        self.assertEqual(strap.parent, leaf.parent)
        self.assertEqual(handle.parent, leaf.parent)
        before_fixed = [tuple(v) for v in self.points(fixed)]
        before_local = [tuple(leaf.parent.matrix_world.inverted() @ p) for p in self.points(strap)]
        for angle in (0, 15, 45, 75, 90):
            leaf.parent.rotation_euler.z = math.radians(angle)
            self.bpy.context.view_layer.update()
            self.assertEqual(before_fixed, [tuple(v) for v in self.points(fixed)])
            local = [tuple(leaf.parent.matrix_world.inverted() @ p) for p in self.points(strap)]
            self.assertLess(max(abs(a-b) for p,q in zip(before_local,local) for a,b in zip(p,q)), 1e-5)

    def test_pin_and_moving_leaf_have_no_intersecting_volume(self):
        plan, leaf, _, _, _ = self.fixture()
        self.apply(plan)
        pin = self.bpy.data.objects['door_hinge_pin__fixture']
        pivot = leaf.parent.matrix_world.translation
        points = self.points(pin)
        radius = max(math.hypot(v.x-pivot.x, v.y-pivot.y) for v in points)
        for angle in (0, 30, 60, 90):
            leaf.parent.rotation_euler.z = math.radians(angle)
            self.bpy.context.view_layer.update()
            inv = leaf.parent.matrix_world.inverted()
            local = [inv @ v for v in self.points(leaf)]
            # A radial pin must clear the nearest point on the rectangular leaf.
            nearest = [max(min(v[i] for v in local), min(0., max(v[i] for v in local))) for i in (0,1)]
            self.assertGreaterEqual(math.hypot(*nearest)-radius, -1e-6)

    def test_installation_does_not_modify_wall_geometry(self):
        plan, _, _, _, _ = self.fixture()
        walls = {o.name: [tuple(v) for v in self.points(o)] for o in self.bpy.context.scene.objects
                 if o.name.startswith('wall__')}
        self.apply(plan)
        self.assertEqual(walls, {name: [tuple(v) for v in self.points(self.bpy.data.objects[name])]
                                 for name in walls})

    def test_pin_is_three_discrete_short_pins_not_a_continuous_rod(self):
        plan, _, _, _, _ = self.fixture()
        self.apply(plan)
        mesh = self.bpy.data.objects['door_hinge_pin__fixture'].data
        neighbors = {v.index: set() for v in mesh.vertices}
        for edge in mesh.edges:
            a, b = edge.vertices; neighbors[a].add(b); neighbors[b].add(a)
        unseen = set(neighbors); spans = []
        while unseen:
            stack = [unseen.pop()]; component = []
            while stack:
                vertex = stack.pop(); component.append(vertex)
                for other in neighbors[vertex] & unseen:
                    unseen.remove(other); stack.append(other)
            z = [mesh.vertices[i].co.z for i in component]
            spans.append(max(z)-min(z))
        self.assertEqual(len(spans), 3)
        self.assertTrue(all(.05 <= span <= .07 for span in spans), spans)

    def test_all_moving_hardware_and_leaf_clear_fixed_parts_and_jambs_through_full_sweep(self):
        from mathutils.bvhtree import BVHTree
        def tree(obj):
            obj.data.calc_loop_triangles()
            return BVHTree.FromPolygons(self.points(obj),
                [tuple(t.vertices) for t in obj.data.loop_triangles], all_triangles=True)
        for orientation in ('H', 'V'):
            for hinge_sign in (-1, 1):
                for swing_sign in (-1, 1):
                    with self.subTest(orientation=orientation, hinge_sign=hinge_sign, swing_sign=swing_sign):
                        self.setUp()
                        plan, leaf, _, closed, _ = self.fixture(orientation, hinge_sign, swing_sign)
                        receipt = self.apply(plan)['doors'][0]
                        moving = [self.bpy.data.objects[name] for name in receipt['moving_objects']]
                        fixed = [self.bpy.data.objects[name] for name in receipt['fixed_objects']]
                        walls = [o for o in self.bpy.context.scene.objects if o.type == 'MESH' and o.name.startswith(('wall__', 'door_frame__'))]
                        obstacles = [(o, tree(o)) for o in fixed+walls]
                        wall_trees = [tree(o) for o in walls if 'jamb' in o.name]
                        for obj in fixed:
                            distance = min(t.find_nearest(p)[3] for t in wall_trees for p in self.points(obj))
                            self.assertGreaterEqual(distance, 0.)
                            self.assertLessEqual(distance, .010001, obj.name)
                        for angle in range(91):
                            leaf.parent.rotation_euler.z = math.atan2(closed.y, closed.x)+math.radians(receipt['opening_sign']*angle)
                            self.bpy.context.view_layer.update()
                            for obj in moving:
                                moving_tree = tree(obj)
                                for obstacle, obstacle_tree in obstacles:
                                    self.assertFalse(moving_tree.overlap(obstacle_tree),
                                        (orientation, hinge_sign, swing_sign, angle, obj.name, obstacle.name))

    def test_solid_frame_is_inside_unchanged_opening_and_owns_fixed_hinge(self):
        plan, leaf, _, closed, _ = self.fixture()
        before = copy.deepcopy(plan)
        result = self.apply(plan)['doors'][0]
        frames = [self.bpy.data.objects[name] for name in result['frame_objects']]
        self.assertEqual(len(frames), 3)
        self.assertTrue(all(o.type == 'MESH' and len(o.data.polygons) for o in frames))
        self.assertTrue(result['separate_frame_present'])
        parent = self.bpy.data.objects[result['fixed_parent']]
        self.assertIn(parent, frames)
        self.assertTrue(all(self.bpy.data.objects[name].parent == parent for name in result['fixed_objects']))
        self.assertEqual(plan, before)
        leaf.parent.rotation_euler.z = math.atan2(closed.y, closed.x)
        self.bpy.context.view_layer.update()
        points = self.points(leaf)
        self.assertAlmostEqual(max(v.x for v in points)-min(v.x for v in points), .988, places=5)
        self.assertAlmostEqual(max(v.z for v in points)-min(v.z for v in points), 2.352, places=5)
        self.assertAlmostEqual(max(v.y for v in points)-min(v.y for v in points), .045, places=5)
        hinge, strike, head = frames
        gaps = [min(v.x for v in points)-max(v.x for v in self.points(hinge)),
                min(v.x for v in self.points(strike))-max(v.x for v in points),
                min(v.z for v in self.points(head))-max(v.z for v in points)]
        for gap, expected in zip(gaps, (.003, .003, .001)):
            self.assertAlmostEqual(gap, expected, places=5)

    def test_blocked_authored_orientation_selects_first_clear_pose(self):
        plan, leaf, _, _, _ = self.fixture()
        before = copy.deepcopy(plan)
        self.cube('wall__adjacent_exterior', (-.288, .249, 1.5), (.698, .2, 3.))
        result = self.apply(plan)['doors'][0]
        repair = result['orientation_repair']
        self.assertGreater(len(repair['candidates']), 1)
        self.assertLessEqual(len(repair['candidates']), 4)
        self.assertFalse(repair['candidates'][0]['passed'])
        selected = repair['candidates'][repair['selected_index']]
        self.assertTrue(selected['passed'])
        self.assertEqual(selected['tested_angles'], 91)
        self.assertNotEqual(repair['selected_index'], 0)
        self.assertEqual(self.bpy.data.objects[result['frame_objects'][0]]['frame_role'], 'hinge_jamb')
        self.assertEqual(plan, before)
        radial = leaf.parent.matrix_world.col[0].to_3d()
        self.assertAlmostEqual(radial.length, 1., places=5)
        self.assertAlmostEqual(radial.z, 0., places=5)

    def test_no_four_way_escape_fails_with_measured_candidate_evidence(self):
        plan, _, _, _, _ = self.fixture()
        self.cube('wall__positive_blocker', (.5, .3, 1.5), (1.4, .2, 3.))
        self.cube('wall__negative_blocker', (.5, -.3, 1.5), (1.4, .2, 3.))
        before = copy.deepcopy(plan)
        with self.assertRaises(ValueError) as caught:
            self.apply(plan)
        candidates = caught.exception.evidence['candidates']
        self.assertEqual(len(candidates), 4)
        self.assertTrue(all(not c['passed'] and c['first_collision'] for c in candidates))
        self.assertEqual(plan, before)

    def test_collision_free_leaf_prefers_hinge_clear_of_neighbor_door_approach(self):
        from door_kinematics import _repair_orientation
        plan, leaf, _, _, _ = self.fixture()
        record = self.apply(plan)['doors'][0]
        # A neighboring perpendicular doorway is reachable by a detour, but
        # the low-hinge open leaf crosses its straight body-width approach.
        plan['rooms'] = [dict(room_id='room', bounds_m=[-.374, .1, 2., 2.])]
        plan['doors'].append(dict(door_id='neighbor', room_ids=['room'],
            wall_orientation='V', wall_line_m=-.374, door_interval_m=[.16, 1.16]))
        before = copy.deepcopy(plan)
        _repair_orientation(self.bpy, plan, plan['doors'][0], record)
        repair = record['orientation_repair']
        # This checks the generated geometry, independent of diagnostic fields.
        self.assertGreater(min(p.x for p in self.points(leaf)), .8)
        self.assertTrue(repair['candidates'][0]['passed'])
        self.assertEqual(repair['candidates'][repair['selected_index']]['tested_angles'], 91)
        self.assertEqual(len(repair['candidates']), 2)
        self.assertEqual(plan, before)

    def physics_payload(self, moving, obstacle, open_surface=False):
        def item(obj, did):
            obj.data.calc_loop_triangles()
            triangles = [list(t.vertices) for t in obj.data.loop_triangles]
            if open_surface:
                triangles = triangles[2:]
            return dict(name=obj.name, door_id=did, points=[list(p) for p in self.points(obj)],
                        triangles=triangles)
        return dict(schema='rhg.door_physics_input.v1', scene_id='test', blend_sha256='test-source',
            doors=[dict(door_id='fixture', closed_yaw_deg=0., authored_yaw_deg=90., opening_sign=1,
                hinge_xyz_m=[0.,0.,0.], limits_deg=[0.,90.], leaf=moving.name, moving_objects=[moving.name])],
            objects=[item(moving, 'fixture'), item(obstacle, None)])

    def test_production_gate_detects_hardware_and_near_axis_and_leaf_end_collisions(self):
        from verify_door_sweep import evaluate_payload
        for name, center, dimensions in (
            ('door_leaf_hinge_strap__fixture__0', (.015, 0., 1.2), (.01,.01,.01)),
            ('door_leaf__fixture', (.015, 0., .007), (.01,.01,.001))):
            with self.subTest(name=name, center=center):
                self.setUp()
                moving = self.cube(name, (.5,0.,1.182), (1.,.045,2.352))
                fixed = self.cube('door_hinge_pin__fixture', center, dimensions)
                report = evaluate_payload(self.physics_payload(moving, fixed))
                self.assertFalse(report['passed'])
                self.assertTrue(report['doors'][0]['failures'])

    def test_production_gate_open_mesh_containment_is_unknown_not_pass(self):
        from verify_door_sweep import evaluate_payload
        moving = self.cube('door_leaf__fixture', (.5,0.,1.182), (1.,.045,2.352))
        fixed = self.cube('door_hinge_pin__fixture', (.015,0.,1.2), (.01,.01,.01))
        report = evaluate_payload(self.physics_payload(moving, fixed, open_surface=True))
        self.assertFalse(report['passed'])
        self.assertTrue(report['doors'][0]['unknowns'])

    def test_production_gate_rejects_fixed_frame_wall_penetration_without_moving_contact(self):
        from verify_door_sweep import evaluate_payload
        moving=self.cube('door_leaf__fixture',(.5,0.,1.182),(1.,.045,2.352))
        frame=self.cube('door_frame__fixture__head',(2.,2.,2.38),(1.,.21,.04))
        wall=self.cube('wall__door_lintel__fixture__structural_soffit_shadow',(2.,2.1,2.382),(1.17,.236,.036))
        payload=self.physics_payload(moving,frame)
        wall.data.calc_loop_triangles()
        payload['objects'].append(dict(name=wall.name,door_id=None,points=[list(p) for p in self.points(wall)],
                                      triangles=[list(t.vertices) for t in wall.data.loop_triangles]))
        report=evaluate_payload(payload)
        self.assertFalse(report['passed'])
        self.assertTrue(any(e.get('phase') == 'fixed_installation' for e in report['doors'][0]['failures']))

    def test_production_verifier_cli_exits_nonzero_for_negative_payload(self):
        import gzip
        import json
        import subprocess
        import tempfile
        moving=self.cube('door_leaf__fixture',(.5,0.,1.182),(1.,.045,2.352))
        fixed=self.cube('door_hinge_pin__fixture',(.015,0.,1.2),(.01,.01,.01))
        with tempfile.TemporaryDirectory(prefix='rhg_door_negative_cli_') as folder:
            payload=Path(folder)/'input.json.gz'; output=Path(folder)/'negative.json'
            with gzip.open(payload,'wt') as stream:
                json.dump(self.physics_payload(moving,fixed),stream)
            result=subprocess.run([self.bpy.app.binary_path,'--background','--threads','2','--python-exit-code','1',
                '--python',str(CODE/'verify_door_sweep.py'),'--','--input',str(payload),'--out',str(output)],
                capture_output=True,text=True,timeout=30)
            self.assertFalse(json.loads(output.read_text())['passed'])
            self.assertNotEqual(result.returncode,0,result.stdout)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]], verbosity=2)
