"""Opt-in actual cooktop/counter import, save and independent mesh readback."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

NATIVE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(NATIVE))


def worker(plan_path,output):
    import bpy
    from mathutils import Vector
    from surface_contact_readback import validate
    spec=importlib.util.spec_from_file_location('seam_reopen_compositor',NATIVE.parent/'base/blender_compose_asset_first_scene.py')
    comp=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(comp)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    plan=json.loads(Path(plan_path).read_text())
    pairs=[]
    for index,pair in enumerate(plan):
        measurements=[]
        for side,item in enumerate(pair):
            measurements.append(comp._import_entity(dict(item,entity_id=f'seam_{index}_{side}')))
        pairs.append(measurements)
    blend=Path(output)/'actual_cooktop_seams.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(blend))
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    records=[]
    for index,measurements in enumerate(pairs):
        for side,m in enumerate(measurements):
            points=[obj.matrix_world@v.co for name in m['mesh_object_names']
                    for obj in [bpy.data.objects[name]] for v in obj.data.vertices]
            m['entity_id']=f'seam_{index}_{side}'
            m['world_bbox_m']=[[min(p[i] for p in points) for i in range(3)],
                               [max(p[i] for p in points) for i in range(3)]]
        parent,child=measurements
        cache={}
        receipt=validate(bpy,dict(entity_id=child['entity_id']),child,parent,comp,cache)
        polygon=plan[index][1]['support_contact_measurement']['seam_bridging']['seam_polygons_parent_xy_m'][0]
        x=sum(p[0] for p in polygon[:-1])/(len(polygon)-1)
        y=sum(p[1] for p in polygon[:-1])/(len(polygon)-1)
        center=plan[index][0]['center_xy_m']
        near,normal,face,distance=cache[(parent['entity_id'],'upward')].find_nearest(
            Vector((center[0]+x,center[1]+y,child['world_bbox_m'][0][2])),.005001)
        records.append(dict(asset_id=plan[index][1]['asset_id'],
            bottom_gap_m=child['world_bbox_m'][0][2]-parent['world_bbox_m'][1][2],
            native_readback_passed=receipt['passed'],samples=len(receipt['samples']),
            nearest_surface_samples=sum(r['contact_method']!='vertical_ray' for r in receipt['samples']),
            maximum_contact_distance_m=max(r['contact_distance_m'] for r in receipt['samples']),
            targeted_seam_nearest_distance_m=distance,
            targeted_seam_nearest_normal_z=None if normal is None else normal.z,
            planned_contact=plan[index][1]['support_contact_measurement']))
    (Path(output)/'readback.json').write_text(json.dumps(dict(
        blend_sha256=hashlib.sha256(blend.read_bytes()).hexdigest(),
        physics_qualified=False,pairs=records),indent=2))


@unittest.skipUnless(os.environ.get('RHG_TEST_BLENDER'),'Requires explicit CPU Blender binary')
class NativeCooktopSeamReopenTests(unittest.TestCase):
    def test_actual_two_cooktops_saved_contact_and_native_gate(self):
        from layout_surface_feedback import load,attach
        from source_support import polygon_hull
        from support_regions import contact_pose
        configured=os.environ.get('RHG_SUPPORT_REAL_CASE')
        if not configured:
            self.skipTest('Set RHG_SUPPORT_REAL_CASE to an immutable native geometry fixture')
        directory=Path(configured)
        rows=json.loads((directory/'_candidate_snapshot.json').read_text())
        request=json.loads((directory/'eligible_scene_request.json').read_text())
        parent=attach(next(r for r in rows if r['asset_id']=='r9_derived_kitchen:native_counter:20261014_v1'),load(request))
        parent.update(entity_id='counter',center_xy_m=[1.203,4.81417535],yaw_deg=0,base_z_m=0,
                      layout_slot_id='kitchen_counter')
        pairs=[]
        for prefix in ('f722b112','20c1f9e9'):
            raw=next(r for r in rows if prefix in r['asset_id'])
            hull=polygon_hull([(x,y) for x,y,z in raw['source_support_geometry']['bottom_vertices_xyz_m'] if z<=.005])
            child=dict(raw,entity_id='cooktop',role='oven',layout_slot_id='kitchen_cooktop',
                       supported_by_entity_id='counter',center_xy_m=[1.503,4.81417535],yaw_deg=0,
                       base_z_m=.9,_layout_contact_hull=hull)
            pose,errors=contact_pose(parent,child)
            self.assertEqual(errors,[])
            pairs.append([parent,pose])
        with tempfile.TemporaryDirectory(prefix='cooktop_seam_saved_') as temporary:
            output=Path(os.environ.get('RHG_SUPPORT_SEAM_REOPEN_OUTPUT',temporary))
            output.mkdir(parents=True,exist_ok=True)
            plan=output/'plan.json';plan.write_text(json.dumps(pairs))
            with (output/'blender.log').open('w') as log:
                result=subprocess.run([os.environ['RHG_TEST_BLENDER'],'--background',
                    '--factory-startup','--threads','2','--python-exit-code','1',
                    '--python',str(Path(__file__).resolve()),'--','--worker',str(plan),str(output)],
                    stdout=log,stderr=subprocess.STDOUT,timeout=180)
            self.assertEqual(result.returncode,0,str(output/'blender.log'))
            report=json.loads((output/'readback.json').read_text())
            for pair in report['pairs']:
                with self.subTest(asset=pair['asset_id']):
                    self.assertGreaterEqual(pair['bottom_gap_m'],0.)
                    self.assertLessEqual(pair['bottom_gap_m'],1e-5)
                    self.assertTrue(pair['native_readback_passed'])
                    self.assertLessEqual(pair['maximum_contact_distance_m'],.005001)
                    self.assertIsNotNone(pair['targeted_seam_nearest_distance_m'])
                    self.assertLessEqual(pair['targeted_seam_nearest_distance_m'],.005001)
                    self.assertGreaterEqual(pair['targeted_seam_nearest_normal_z'],.95)


if __name__=='__main__':
    if '--worker' in sys.argv:
        index=sys.argv.index('--worker');worker(sys.argv[index+1],sys.argv[index+2])
    else:
        unittest.main()
