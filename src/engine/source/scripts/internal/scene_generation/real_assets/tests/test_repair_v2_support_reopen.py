"""Opt-in CPU Blender test of native assets through save/reopen and exact solids."""
import copy
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import unittest

NATIVE=Path(__file__).resolve().parents[1]
ROOT=NATIVE.parents[4]
sys.path.insert(0,str(NATIVE))


def worker(plan_path,output):
    import bpy
    spec=importlib.util.spec_from_file_location('support_reopen_compositor',NATIVE.parent/'base/blender_compose_asset_first_scene.py')
    compositor=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(compositor)
    plan=json.loads(Path(plan_path).read_text())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    records=[]
    for index,row in enumerate(plan['pairs']):
        measurements=[]
        for side,item in enumerate(row['entities']):
            item=dict(item,entity_id='precision_%02d_%d'%(index,side))
            measurements.append(compositor._import_entity(item))
        records.append(dict(label=row['label'],planned_base_z_m=row['entities'][1]['base_z_m'],
            objects=[m['mesh_object_names'] for m in measurements]))
    blend=Path(output)/'native_contact.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(blend))
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    for row in records:
        groups=[]
        for names in row.pop('objects'):
            meshes=[]
            for name in names:
                obj=bpy.data.objects[name]
                obj.data.calc_loop_triangles()
                meshes.append(dict(name=name,vertices=[list(obj.matrix_world@v.co) for v in obj.data.vertices],
                    triangles=[list(t.vertices) for t in obj.data.loop_triangles]))
            groups.append(meshes)
        row['meshes']=groups
        row['bottom_gap_m']=min(v[2] for m in groups[1] for v in m['vertices'])-max(v[2] for m in groups[0] for v in m['vertices'])
    result=dict(schema='rhg.native-support-reopen-test.v1',blender_version=bpy.app.version_string,
        blend_sha256=hashlib.sha256(blend.read_bytes()).hexdigest(),
        source_blend_modified=False,render_executed=False,physics_executed=False,pairs=records)
    (Path(output)/'readback.json').write_text(json.dumps(result))


@unittest.skipUnless(os.environ.get('RHG_SUPPORT_REOPEN_SCENE') and os.environ.get('RHG_TEST_BLENDER'),
                     'Requires explicit saved real scene and CPU Blender binary')
class NativeSupportReopenTests(unittest.TestCase):
    def test_native_import_save_reopen_has_no_overlap_and_strict_contact(self):
        from support_regions import contact_pose
        from source_support import polygon_hull
        sys.path.insert(0,str(ROOT))
        from geometry_validation import _mesh,solid_backend
        import numpy as np
        scene=Path(os.environ['RHG_SUPPORT_REOPEN_SCENE'])
        manifest=json.loads((scene/'composition_manifest.runtime.json').read_text())
        rows={e['entity_id']:e for e in manifest['entities']}
        parent=copy.deepcopy(rows['living__coffee_table__01__real_low_coffee_table'])
        child=copy.deepcopy(rows['living__cup__06__coffee_cup'])
        receipt=child['selected_support_surface']
        evidence=Path(receipt['evidence_path'])
        self.assertEqual(hashlib.sha256(evidence.read_bytes()).hexdigest(),receipt['evidence_sha256'])
        row=json.loads(evidence.read_text())['records'][parent['pool_candidate_key']]
        parent['_surface_feedback']=dict(row,evidence_path=str(evidence),evidence_sha256=receipt['evidence_sha256'])
        child['_layout_contact_hull']=polygon_hull([(x,y) for x,y,z in
            child['source_support_geometry']['bottom_vertices_xyz_m'] if z<=.005])
        pairs=[]
        relative=[child['center_xy_m'][i]-parent['center_xy_m'][i] for i in (0,1)]
        # Include both sides of float32 addition boundaries, beyond ordinary
        # room heights, to exercise double-rounding in the native importer.
        for z in (parent['base_z_m'],.263171918,1.918235719,2.510281319,
                  1.6007999999999998,1.6038,1.6058999999999999):
            for yaw,offset in ((0.,0.),(37.,10.),(90.,100.)):
                a,b=copy.deepcopy(parent),copy.deepcopy(child)
                angle=math.radians(yaw)
                a.update(base_z_m=z,yaw_deg=yaw,center_xy_m=[parent['center_xy_m'][0]+offset,parent['center_xy_m'][1]])
                b.update(yaw_deg=yaw,center_xy_m=[a['center_xy_m'][0]+math.cos(angle)*relative[0]-math.sin(angle)*relative[1],
                    a['center_xy_m'][1]+math.sin(angle)*relative[0]+math.cos(angle)*relative[1]])
                pose,errors=contact_pose(a,b)
                self.assertEqual(errors,[])
                pairs.append(dict(label=dict(parent_base_z_m=z,yaw_deg=yaw,xy_offset_m=offset),entities=[a,pose]))
        output=Path(os.environ['RHG_SUPPORT_REOPEN_OUTPUT'])
        output.mkdir(parents=True,exist_ok=False)
        plan=output/'plan.json'
        plan.write_text(json.dumps(dict(pairs=pairs)))
        command=[os.environ['RHG_TEST_BLENDER'],'--background','--factory-startup','--threads','2',
            '--python',str(Path(__file__).resolve()),'--','--worker',str(plan),str(output)]
        with (output/'blender.log').open('w') as log:
            completed=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=180)
        self.assertEqual(completed.returncode,0,str(output/'blender.log'))
        result=json.loads((output/'readback.json').read_text())
        backend=solid_backend()
        for pair in result['pairs']:
            groups=[[_mesh(mesh,backend,np)[2] for mesh in meshes] for meshes in pair.pop('meshes')]
            self.assertTrue(all(s is not None for group in groups for s in group),'Native solid unknown')
            volumes=[]
            for a in groups[0]:
                for b in groups[1]:
                    overlap=a^b
                    self.assertEqual(overlap.status(),backend.Error.NoError)
                    volumes.append(overlap.volume())
            pair['overlap_volume_m3']=sum(volumes)
        (output/'analysis.json').write_text(json.dumps(result,indent=2))
        for pair in result['pairs']:
            with self.subTest(**pair['label']):
                self.assertGreaterEqual(pair['bottom_gap_m'],0.)
                self.assertLessEqual(pair['bottom_gap_m'],1e-5)
                self.assertEqual(pair['overlap_volume_m3'],0.)


if __name__=='__main__':
    if '--worker' in sys.argv:
        index=sys.argv.index('--worker')
        worker(sys.argv[index+1],sys.argv[index+2])
    else:
        unittest.main()
