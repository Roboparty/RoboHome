"""Independent saved geometry must measure, not inherit, cooktop seam evidence."""
import copy
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from engine.tests.test_geometry_validation import box, entity


class SavedMeshSeamTests(unittest.TestCase):
    def setUp(self):
        self.geometry = importlib.import_module(
            'engine.geometry_validation')
        self.assertEqual(Path(self.geometry.__file__).resolve(),
                         Path(__file__).resolve().parents[1] / 'geometry_validation.py')

    def fixture(self, width=.003126, gap=0., child_bounds=None, center_vertex=False):
        low, high = child_bounds or ([-.274, -.234, .9+gap], [.274, .234, 1.+gap])
        child = entity('cooktop', low, high, 'counter')
        child.update(role='oven', layout_slot_id='kitchen_cooktop', room_id='kitchen')
        parent = entity('counter', [-1, -.5, 0], [1, .5, .9])
        parent.update(role='cabinet', layout_slot_id='kitchen_counter', room_id='kitchen')
        meshes = [box('floor', [-3,-3,-.2], [3,3,0]),
                  box('left', [-1,-.5,0], [-width/2,.5,.9], 'counter'),
                  box('right', [width/2,-.5,0], [1,.5,.9], 'counter'),
                  box('cooktop', low, high, 'cooktop')]
        if center_vertex:
            mesh = meshes[-1]
            mesh['vertices'].append([0., 0., low[2]])
            mesh['triangles'][:2] = [[0,2,8], [2,3,8], [3,1,8], [1,0,8]]
        return dict(entities=[parent,child]), dict(world_vertices=True, meshes=meshes)

    def audit(self, *args, **kwargs):
        manifest, payload = self.fixture(*args, **kwargs)
        return self.geometry.audit_meshes(manifest, payload, {})

    def contact(self, result):
        return next(c for c in result['contact_checks'] if c['entity_id']=='cooktop')

    def test_actual_3126mm_seam_passes_with_raw_missing_area_preserved(self):
        result = self.audit()
        self.assertTrue(result['geometry_passed'], result)
        contact = self.contact(result)
        self.assertAlmostEqual(contact['unsupported_area_m2'], .003126*.468)
        self.assertAlmostEqual(contact['support_coverage'], 1-.003126/.548)
        seam = contact['seam_bridging']
        self.assertEqual(seam['policy'], 'rigid_cooktop_counter_interior_seam_v1')
        self.assertAlmostEqual(seam['maximum_unsupported_width_m'], .003126)
        self.assertEqual(seam['physical_stability'], 'unknown_not_simulated')
        self.assertIs(seam['source_region_modified'], False)
        self.assertIs(seam['physical_qualified'], False)

    def test_inclusive_10mm_width_and_positive_contact_level(self):
        for width in (.001, .003126, .01):
            with self.subTest(width=width):
                result = self.audit(width, gap=5e-6)
                self.assertTrue(result['geometry_passed'], result)

    def test_raw_seam_ray_misses_are_retained_not_fabricated_as_contact(self):
        result = self.audit(center_vertex=True)
        self.assertTrue(result['geometry_passed'], result)
        contact = self.contact(result)
        self.assertIn(None, contact['gaps_m'])
        self.assertGreater(contact['seam_bridging']['unsupported_sample_count'], 0)

    def test_negative_gaps_and_collision_still_fail(self):
        # Any negative support gap still fails the support contact and the scene.
        # Solid interpenetration is judged by equivalent penetration depth: a
        # sub-tolerance sink (<= contact_tolerance_m, 1e-5 m) is a contact, not a
        # 'collision' diagnostic; a deeper one is still a collision.
        for gap, collision in ((-1e-7, False), (-1e-6, False), (-.001, True)):
            with self.subTest(gap=gap):
                result = self.audit(gap=gap)
                self.assertFalse(result['geometry_passed'], result)
                self.assertFalse(self.contact(result)['passed'])
                self.assertEqual(any(d['code']=='collision' for d in result['diagnostics']), collision)

    def test_positive_gap_beyond_actual_contact_tolerance_fails(self):
        self.assertFalse(self.audit(gap=1.01e-5)['geometry_passed'])

    def test_configured_looser_tolerance_does_not_relax_seam_contact(self):
        manifest, payload = self.fixture(gap=5e-5)
        result = self.geometry.audit_meshes(manifest,payload,dict(contact_tolerance_m=1e-4))
        self.assertFalse(result['geometry_passed'])

    def test_wide_seam_fails_even_with_high_area_coverage(self):
        self.assertFalse(self.audit(.010001)['geometry_passed'])

    def test_child_edge_ending_inside_gap_is_overhang_not_bridge(self):
        result = self.audit(child_bounds=([-.274,-.234,.9], [0.,.234,1.]))
        self.assertFalse(result['geometry_passed'])

    def test_outer_counter_edge_overhang_fails_even_if_small(self):
        result = self.audit(child_bounds=([.453,-.234,.9], [1.001,.234,1.]))
        self.assertFalse(result['geometry_passed'])

    def test_wrong_semantics_parent_or_floor_cannot_get_exception(self):
        for change in ('role','slot','parent_slot','parent_relation','floor'):
            manifest,payload = self.fixture()
            parent,child=manifest['entities']
            if change=='role': child['role']='cup'
            elif change=='slot': child['layout_slot_id']='table_cup'
            elif change=='parent_slot': parent['layout_slot_id']='dining_table'
            elif change=='parent_relation': child.pop('supported_by_entity_id')
            else:
                child.pop('supported_by_entity_id')
                child['support_type']='floor'
            with self.subTest(change=change):
                self.assertFalse(self.geometry.audit_meshes(manifest,payload,{})['geometry_passed'])

    def test_large_hole_and_narrow_real_hole_are_not_bridged(self):
        backend=self.geometry.solid_backend()
        for width in (.003126, .1):
            manifest,payload=self.fixture()
            solid=(backend.Manifold.cube((2,1,.9)).translate((-1,-.5,0)) -
                   backend.Manifold.cube((width,.1,.9)).translate((-width/2,-.05,0)))
            native=solid.to_mesh64()
            payload['meshes'][1:3]=[dict(name='counter_with_hole',entity_id='counter',
                vertices=native.vert_properties[:,:3].tolist(),triangles=native.tri_verts.tolist())]
            with self.subTest(width=width):
                self.assertFalse(self.geometry.audit_meshes(manifest,payload,{})['geometry_passed'])

    def test_multiple_valid_seams_cannot_exceed_five_percent_missing(self):
        manifest,payload=self.fixture()
        panels=[]
        left=-1.
        for i,center in enumerate((-.2,-.1,0.,.1,.2)):
            panels.append(box('panel'+str(i),[left,-.5,0],[center-.005,.5,.9],'counter'))
            left=center+.005
        panels.append(box('panel5',[left,-.5,0],[1,.5,.9],'counter'))
        payload['meshes'][1:3]=panels
        result=self.geometry.audit_meshes(manifest,payload,{})
        self.assertFalse(result['geometry_passed'])
        self.assertLess(self.contact(result)['support_coverage'], .95)

    def test_rotated_saved_meshes_measure_world_geometry(self):
        manifest,payload=self.fixture()
        angle=.43
        matrix=np.array([[math.cos(angle),-math.sin(angle),0],
                         [math.sin(angle),math.cos(angle),0],[0,0,1]])
        for mesh in payload['meshes']:
            mesh['vertices']=(np.asarray(mesh['vertices']) @ matrix.T).tolist()
        for row in manifest['entities']:
            points=np.concatenate([m['vertices'] for m in payload['meshes']
                                   if m['entity_id']==row['entity_id']])
            row['world_bbox_m']=[points.min(axis=0).tolist(),points.max(axis=0).tolist()]
        self.assertTrue(self.geometry.audit_meshes(manifest,payload,{})['geometry_passed'])

    def test_spoofed_native_receipt_is_irrelevant_and_inputs_unchanged(self):
        for width,expected in ((.003126,True),(.02,False)):
            manifest,payload=self.fixture(width)
            manifest['entities'][1]['support_contact_measurement']={
                'passed':not expected,'seam_bridging':{'passed':not expected,
                    'maximum_unsupported_width_m':0.,'actual_support_fraction':1.}}
            before=copy.deepcopy((manifest,payload))
            result=self.geometry.audit_meshes(manifest,payload,{})
            self.assertIs(result['geometry_passed'],expected)
            self.assertEqual((manifest,payload),before)

    def test_helper_bytes_bound_in_validation_evidence(self):
        helper=Path(self.geometry.__file__).with_name('saved_mesh_seams.py')
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory)
            scene=base/'scene.blend'
            scene.write_bytes(b'saved-scene-fixture')
            manifest=base/'manifest.json'
            manifest.write_text(json.dumps(dict(scene_id='scene',entities=[])))
            measurement=importlib.import_module(
                'engine.real_test.measure_saved_scene')
            with patch.object(measurement,'measure_saved_scene',side_effect=RuntimeError('stop before Blender')):
                result=self.geometry.validate_generated_scene(
                    dict(geometry_validation=dict(enabled=True)),manifest,base/'out',timeout_s=10)
            self.assertEqual(result['input_sha256'][str(helper)],
                             hashlib.sha256(helper.read_bytes()).hexdigest())
            self.assertIs(result['physical_qualified'],False)

    @unittest.skipUnless(os.environ.get('RHG_TEST_BLENDER'), 'Requires explicit CPU Blender')
    def test_actual_two_saved_cooktop_mesh_contact_gates(self):
        root=Path(self.geometry.__file__).resolve().parent
        fixture=root/'runs/support_seam_saved_02'
        blend=fixture/'actual_cooktop_seams.blend'
        before=hashlib.sha256(blend.read_bytes()).hexdigest()
        self.assertEqual(before,json.loads((fixture/'readback.json').read_text())['blend_sha256'])
        script="""
import bpy,json,sys
from pathlib import Path
args=sys.argv[sys.argv.index('--')+1:]
bpy.ops.wm.open_mainfile(filepath=args[0])
rows=[]
for obj in bpy.context.scene.objects:
    if obj.type!='MESH':continue
    obj.data.calc_loop_triangles()
    rows.append(dict(name=obj.name,entity_id=obj.get('entity_id'),
        vertices=[list(obj.matrix_world @ v.co) for v in obj.data.vertices],
        triangles=[list(t.vertices) for t in obj.data.loop_triangles]))
Path(args[1]).write_text(json.dumps(dict(world_vertices=True,meshes=rows),allow_nan=False))
"""
        with tempfile.TemporaryDirectory(prefix='saved_mesh_actual_seam_') as directory:
            exported=Path(directory)/'meshes.json'
            result=subprocess.run([os.environ['RHG_TEST_BLENDER'],'--background',
                '--factory-startup','--threads','2','--python-exit-code','1',
                '--python-expr',script,'--',str(blend),str(exported)],
                stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=120,text=True)
            self.assertEqual(result.returncode,0,result.stdout[-4000:])
            data=json.loads(exported.read_text())
            plan=json.loads((fixture/'plan.json').read_text())
            measured_seams=0
            reports=[]
            for index,pair in enumerate(plan):
                identifiers=[f'seam_{index}_{side}' for side in (0,1)]
                meshes=[m for m in data['meshes'] if m['entity_id'] in identifiers]
                rows=[]
                for side,identifier in enumerate(identifiers):
                    points=np.concatenate([m['vertices'] for m in meshes if m['entity_id']==identifier])
                    row=copy.deepcopy(pair[side])
                    row.update(entity_id=identifier,room_id='kitchen',
                        world_bbox_m=[points.min(axis=0).tolist(),points.max(axis=0).tolist()])
                    if side:row['supported_by_entity_id']=identifiers[0]
                    rows.append(row)
                bottom=rows[0]['world_bbox_m'][0][2]
                meshes.append(box('fixture_floor',[-3,-3,bottom-.2],[6,8,bottom]))
                gate=self.geometry.audit_meshes(dict(entities=rows),dict(world_vertices=True,meshes=meshes),{})
                contact=next(c for c in gate['contact_checks'] if c['entity_id']==identifiers[1])
                with self.subTest(asset=pair[1]['asset_id']):
                    self.assertTrue(contact['passed'],contact)
                    if contact.get('flat_contact_region_checked') and contact['unsupported_area_m2']>1e-12:
                        measured_seams+=1
                        self.assertIn('seam_bridging',contact,contact)
                        self.assertAlmostEqual(contact['seam_bridging']['maximum_unsupported_width_m'],
                                               .003125607967376709,places=6)
                        self.assertGreaterEqual(contact['seam_bridging']['minimum_actual_contact_gap_m'],0.)
                        self.assertLessEqual(contact['seam_bridging']['maximum_actual_contact_gap_m'],1e-5)
                    else:
                        # Some real undersides have only extreme vertices, not
                        # a flat bottom face. Retain the existing strict rays;
                        # do not invent a contact polygon from their bbox/hull.
                        self.assertNotIn('seam_bridging',contact)
                        self.assertTrue(all(g is not None and 0<=g<=1e-5 for g in contact['gaps_m']))
                    reports.append(dict(asset_id=pair[1]['asset_id'],contact=contact,
                        geometry_complete=gate['complete'],geometry_passed=gate['geometry_passed'],
                        pending_fields=gate['pending_fields'],physical_qualified=False))
            self.assertGreaterEqual(measured_seams,1,'Actual fixture must exercise the new seam path')
            if os.environ.get('RHG_SAVED_SEAM_GATE_OUTPUT'):
                output=Path(os.environ['RHG_SAVED_SEAM_GATE_OUTPUT'])
                output.mkdir(parents=True,exist_ok=False)
                pins={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in
                      (blend,Path(self.geometry.__file__),root/'saved_mesh_seams.py',Path(__file__))}
                (output/'readback.json').write_text(json.dumps(dict(input_sha256=pins,
                    exported_mesh_sha256=hashlib.sha256(exported.read_bytes()).hexdigest(),
                    scene_modified=False,physical_qualified=False,pairs=reports),indent=2))
        self.assertEqual(hashlib.sha256(blend.read_bytes()).hexdigest(),before)


if __name__=='__main__':
    unittest.main()
