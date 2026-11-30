"""Independent, source-bound structural visibility never supplies furnishing evidence."""
import copy
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_visibility_plan import manifest, evidence, load_runner, build_visibility_plan, audit_visibility


def structure_evidence(plan):
    result = evidence(plan)
    mapping = {rid: n for n, rid in enumerate(plan['room_ids'], 1)}
    result['room_index_map'] = mapping
    binding = {key: result[key] for key in ('scene_id', 'source_sha256', 'source_manifest_sha256')}
    result['room_structure'] = dict(schema='rhg.room-floor-index.v1', passed=True,
        geometry_schema='rhg.continuous-room-partitioned-floor.v1',
        room_bounds_m=plan['room_bounds_m'], region_room_ids=plan['floor_region_room_ids'],
        regions={rid: dict(object_name='floor__whole_house', material_slots=[plan['floor_region_room_ids'].index(rid)+1], index=n,
                           top_face_count=1, top_face_area_m2=10.) for rid, n in mapping.items()}, **binding)
    result['files_sha256']['material.exr'] = 'c'*64
    for view in result['views']:
        view['material_index'] = dict(path='material.exr', sha256='c'*64, decoded=True,
                                      dimensions=[plan['width'], plan['height']])
        view['room_mask_source'] = 'material_index'
        view['room_pixels'] = {rid: (12 if rid in view['camera']['room_ids'] else 0)
                               for rid in mapping}
    return result


class RoomStructureTests(unittest.TestCase):
    def plan(self, empty=True):
        m = manifest()
        if empty:
            m['entities'] = []
        return build_visibility_plan(m)

    def test_sorted_json_roundtrip_preserves_native_floor_region_order(self):
        import json
        p=self.plan()
        e=structure_evidence(p)
        sorted_plan=json.loads(json.dumps(p,sort_keys=True))
        self.assertTrue(audit_visibility(sorted_plan,e)['passed'])
        self.assertEqual(sorted_plan['floor_region_room_ids'], ['living','kitchen'])

    def test_empty_rooms_pass_only_with_source_bound_visible_structure(self):
        p = self.plan()
        result = audit_visibility(p, structure_evidence(p))
        self.assertTrue(result['passed'], result)
        self.assertEqual(result['room_coverage'], {'kitchen': 'sufficient', 'living': 'sufficient'})
        self.assertFalse(result['appearance_qualified'])
        self.assertEqual(result['target_coverage'], {})

    def test_legacy_receipt_with_furniture_pixels_still_pending_room_evidence(self):
        p = self.plan(empty=False)
        result = audit_visibility(p, evidence(p))
        self.assertEqual(result['status'], 'pending')
        self.assertEqual(result['target_coverage'], {'sink':'sufficient','table':'sufficient'})
        self.assertEqual(result['uncovered_room_ids'], p['room_ids'])

    def test_foreground_occlusion_cannot_be_replaced_by_projected_room_bounds(self):
        p = self.plan()
        e = structure_evidence(p)
        for v in e['views']:
            v['room_pixels'] = {r:0 for r in p['room_ids']}
            v['room_mask_pixels'] = {r:999 for r in p['room_ids']}
            v['all_corners_in_frame'] = True
        r = audit_visibility(p, e)
        self.assertEqual(r['status'], 'pending')
        self.assertEqual(r['room_coverage'], {'kitchen':'not_visible','living':'not_visible'})

    def test_room_mapping_and_structure_binding_reject_tampering(self):
        p = self.plan()
        for bad in ('map','region','bounds','source','manifest','schema','geometry','area','slot','object'):
            e = structure_evidence(p)
            s=e['room_structure']
            if bad=='map': e['room_index_map']['living']=1
            elif bad=='region': s['regions']['living']['index']=1
            elif bad=='bounds': s['room_bounds_m']={}
            elif bad=='source': s['source_sha256']='b'*64
            elif bad=='manifest': s['source_manifest_sha256']='b'*64
            elif bad=='schema': s['schema']='unverified'
            elif bad=='geometry': s['geometry_schema']='name_only'
            elif bad=='slot': s['regions']['living']['material_slots']=[99]
            elif bad=='object': s['regions']['living']['object_name']='entity__pretend_floor'
            else: s['regions']['living']['top_face_area_m2']=0
            self.assertEqual(audit_visibility(p,e)['status'], 'failed', bad)

    def test_hash_depth_and_room_pixel_limits_remain_required(self):
        p = self.plan()
        for bad in ('hash','depth','fraction','oversubscribed','unmapped','source'):
            e=structure_evidence(p)
            v=e['views'][0]
            if bad=='hash': e['files_sha256']['material.exr']='b'*64
            elif bad=='depth': v['depth']['valid_pixels']=0
            elif bad=='fraction': v['room_pixels']['kitchen']=1.5
            elif bad=='oversubscribed': v['room_pixels']['kitchen']=101
            elif bad=='unmapped': v['room_pixels']['invented']=8
            else: e['source_sha256_after']='b'*64
            self.assertEqual(audit_visibility(p,e)['status'], 'failed', bad)

    def test_furniture_thresholds_cannot_be_satisfied_by_floor_pixels(self):
        p=self.plan(empty=False)
        e=structure_evidence(p)
        for v in e['views']: v['target_pixels']={t:0 for t in p['target_ids']}
        r=audit_visibility(p,e)
        self.assertEqual(r['uncovered_room_ids'], [])
        self.assertIn('target_visibility_incomplete',r['pending'])
        self.assertEqual(r['target_min_pixels'], {'sink':8,'table':8})

    def test_missing_room_artifact_remains_pending(self):
        p=self.plan()
        e=structure_evidence(p)
        for v in e['views']: del v['material_index']
        self.assertEqual(audit_visibility(p,e)['status'],'pending')

    def test_continuous_floor_validates_native_cells_before_assigning_room_slots(self):
        import importlib.util
        import json
        from types import SimpleNamespace as NS
        from unittest.mock import patch
        path=Path(__file__).resolve().parents[1]/'source/scripts/internal/scene_generation/real_assets/tests/test_floor_slab.py'
        spec=importlib.util.spec_from_file_location('_floor_test_fixtures',path)
        fixtures=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixtures)
        runner=load_runner()
        class Material:
            pass_index=33
            shader='same source shader'
            def copy(self): return copy.copy(self)
        class SavedMesh(fixtures.FakeMesh):
            def from_pydata(self,vertices,edges,faces):
                import struct
                saved=[tuple(struct.unpack('f',struct.pack('f',v))[0] for v in point) for point in vertices]
                super().from_pydata(saved,edges,faces)
        for bad in (None,'room_order','top_slot'):
            floor=fixtures.plan_for_rooms([fixtures.adjacency()])
            vp=build_visibility_plan(dict(scene_id='house',floor_plan=floor,entities=[],source_sha256='a'*64))
            objects={}
            class Factory:
                def new(self,name,data):
                    obj=fixtures.FakeObject(name,data)
                    obj.modifiers=[]
                    objects[name]=obj
                    return obj
                def get(self,name): return objects.get(name)
            material=Material()
            bpy=NS(context=NS(scene=NS(objects=[])),data=NS(materials=[material],objects=Factory(),
                meshes=NS(new=SavedMesh),collections={'01_Floors':NS(objects=NS(link=lambda obj:None))}))
            class BM:
                def from_mesh(self,mesh): self.faces=mesh.polygons
                def to_mesh(self,mesh): mesh.polygons=self.faces
                def free(self): pass
            with patch.dict(sys.modules,{'bmesh':NS(new=BM,ops=NS(recalc_face_normals=lambda *a,**k:None))}):
                obj,_=fixtures.floor_slab.create_floor_slab(bpy,floor,lambda kind:material)
            if bad=='room_order': obj['floor_region_room_ids']=json.dumps(['right','left'])
            if bad=='top_slot':
                next(p for p in obj.data.polygons if p.normal.z>=.999999).material_index=2
            binding=dict(scene_id='house',source_sha256='a'*64,source_manifest_sha256='d'*64)
            if bad:
                with self.assertRaises(ValueError): runner.assign_room_indices(bpy,vp,floor,binding)
                self.assertEqual(material.pass_index,33)
            else:
                mapping,receipt=runner.assign_room_indices(bpy,vp,floor,binding)
                self.assertEqual(mapping,{'left':1,'right':2})
                self.assertEqual(receipt['geometry_schema'],'rhg.continuous-room-partitioned-floor.v1')
                self.assertEqual(material.pass_index,0)
                self.assertEqual(obj.material_slots[0].material,material)
                for slot,rid in enumerate(('left','right'),1):
                    clone=obj.material_slots[slot].material
                    self.assertIsNot(clone,material)
                    self.assertEqual(clone.shader,material.shader)
                    self.assertEqual(clone.pass_index,mapping[rid])

    def test_legacy_floor_requires_metadata_and_actual_room_top_geometry(self):
        from types import SimpleNamespace as NS
        runner=load_runner()
        p=self.plan()
        class Material:
            pass_index=19
            def copy(self): return Material()
        class Matrix:
            def __matmul__(self, point): return point
        class Floor(dict):
            def __init__(self,rid,box):
                super().__init__(room_id=rid)
                self.name='floor__'+rid
                self.type='MESH'
                self.matrix_world=Matrix()
                self.modifiers=[]
                self.material_slots=[NS(material=Material(), link='DATA')]
                lo,hi=box
                vertices=[NS(co=NS(x=x,y=y,z=0.)) for x,y in (
                    (lo[0],lo[1]),(hi[0],lo[1]),(hi[0],hi[1]),(lo[0],hi[1]))]
                class Mesh:
                    def __init__(self):
                        self.vertices=vertices
                        self.polygons=[NS(normal=NS(z=1.),vertices=[0,1,2,3],material_index=0)]
                        self.materials=[Material()]
                    def copy(self): return copy.deepcopy(self)
                self.data=Mesh()
        for bad in (None,'metadata','geometry'):
            floors=[Floor(rid,box) for rid,box in p['room_bounds_m'].items()]
            if bad=='metadata': floors[0]['room_id']='incorrect'
            if bad=='geometry': floors[0].data.vertices[0].co.x+=.2
            objects={obj.name:obj for obj in floors}
            bpy=NS(context=NS(scene=NS(objects=floors)),data=NS(objects=objects,materials=[]))
            binding=dict(scene_id=p['scene_id'],source_sha256=p['source_sha256'],source_manifest_sha256='d'*64)
            if bad:
                with self.assertRaises(ValueError): runner.assign_room_indices(bpy,p,manifest()['floor_plan'],binding)
            else:
                mapping,structure=runner.assign_room_indices(bpy,p,manifest()['floor_plan'],binding)
                self.assertEqual(mapping,{'kitchen':1,'living':2})
                self.assertEqual(structure['geometry_schema'],'rhg.legacy-room-floor.v1')
                self.assertTrue(structure['passed'])
                self.assertEqual(structure['regions']['kitchen']['top_face_area_m2'],16.)

    def test_measured_room_pixels_use_first_visible_material_and_real_depth(self):
        runner=load_runner()
        r=runner.measure_passes([0,0,1,2], [1,1,2,3], 2,2, {'kitchen':1,'living':2},100)
        self.assertEqual(r['target_pixels'], {'kitchen':1,'living':1})
        with self.assertRaises(ValueError):
            runner.measure_passes([1,0,1,2], [1e10,1,2,3],2,2,{'kitchen':1,'living':2},100)

if __name__=='__main__': unittest.main()
