import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))


class StructuralApplicationTests(unittest.TestCase):
    def test_lazy_blender_image_is_loaded_before_decode_gate(self):
        module = self.module()
        class LazyImage:
            has_data=False
            size=[2,2]
            @property
            def pixels(self):
                self.has_data=True
                return [1,1,1,1]
        image=LazyImage()
        module.ensure_image_readable(image,'door_leaf')
        self.assertTrue(image.has_data)
        with self.assertRaises(ValueError):
            module.ensure_image_readable(SimpleNamespace(has_data=False,pixels=[],size=[0,0]),'door_leaf')

    def module(self):
        import structural_material_application as module
        return module

    def test_explicit_roles_exclude_furniture_windows_hardware(self):
        module = self.module()
        self.assertEqual(module.structural_role('shell_internal_wall_01', 'clean_wall'), 'interior_wall')
        self.assertEqual(module.structural_role('interior_door_leaf_01', 'wood'), 'door_leaf')
        self.assertEqual(module.structural_role('interior_door_frame_01_0', 'trim'), 'door_frame')
        for name, material in [('entity__chair__wood','wood'), ('frame__window__01','trim'),
                               ('baseboard__01','trim'), ('interior_door_leaf_01','metal_handle'),
                               ('interior_door_leaf_01','glass')]:
            self.assertIsNone(module.structural_role(name, material))

    def test_continuous_floor_regions_require_the_declared_material_slot(self):
        module = self.module()
        manifest = {
            'floor_geometry_schema': 'rhg.continuous-room-partitioned-floor.v1',
            'floor_region_room_ids': ['living', 'bath'],
            'room_floor_roles': {'living': 'floor_dry', 'bath': 'floor_wet'},
            'roles': {'floor_dry': {}, 'floor_wet': {}},
            'assignments': [
                {'object_name': 'floor__whole_house', 'room_id': 'living', 'role': 'floor_dry',
                 'material_slot_index': 1},
                {'object_name': 'floor__whole_house', 'room_id': 'bath', 'role': 'floor_wet',
                 'material_slot_index': 2},
            ],
        }
        self.assertEqual(module.floor_assignment_failures(manifest), [])
        manifest['assignments'][1]['material_slot_index'] = 1
        self.assertIn({'selected_room_floor_assignment_missing': 'bath'},
                      module.floor_assignment_failures(manifest))

    def test_continuous_floor_applies_a_room_finish_to_each_top_region_slot(self):
        module = self.module()
        class SceneObject(dict):
            pass
        def object_with_slots(name, materials, properties=None):
            obj = SceneObject(properties or {})
            obj.name = name
            obj.type = 'MESH'
            obj.material_slots = [SimpleNamespace(material=SimpleNamespace(name=value))
                                  for value in materials]
            return obj
        floor = object_with_slots('floor__whole_house', ['base', 'left_old', 'bath_old'], {
            'floor_slab_schema': 'rhg.continuous-room-partitioned-floor.v1',
            'floor_region_room_ids': json.dumps(['living', 'bath']),
        })
        objects = [floor, object_with_slots('wall__north', ['wall']),
                   object_with_slots('interior_door_leaf__entry', ['door'])]
        bpy = SimpleNamespace(context=SimpleNamespace(scene=SimpleNamespace(objects=objects)))
        with tempfile.TemporaryDirectory() as directory:
            texture = Path(directory) / 'channel.png'
            texture.write_bytes(b'channel')
            channels = {name: {'source_path': str(texture), 'sha256': module.sha256(texture)}
                        for name in ('baseColor', 'roughness', 'normal')}
            roles = {}
            for role in module.ROLES:
                roles[role] = {'material_id': 'wood', 'family_id': 'wood_family',
                               'channels': {name: {'source_path': str(texture),
                                                   'sha256': module.sha256(texture)}
                                            for name in ('baseColor', 'roughness')},
                               'texture_scale_m': [1, 1]}
            for role in module.FLOOR_ROLES:
                roles[role] = {'material_id': role, 'family_id': role,
                               'channels': channels, 'texture_scale_m': [1, 1],
                               'normal_convention': 'OpenGL'}
            manifest = {'scene_id': 'scene', 'roles': roles,
                        'room_floor_roles': {'living': 'floor_dry', 'bath': 'floor_wet'}}
            with patch.object(module, '_build_material',
                              side_effect=lambda _bpy, _original, role, _spec, _renderer:
                                  SimpleNamespace(name=role)):
                result = module.apply_structural_materials(
                    bpy, manifest, {obj.name for obj in objects}, None,
                    lambda material: {'signature_sha256': material.name})
        self.assertEqual([(row['room_id'], row['material_slot_index'], row['role'])
                          for row in result['assignments'] if row['role'] in module.FLOOR_ROLES],
                         [('living', 1, 'floor_dry'), ('bath', 2, 'floor_wet')])
        self.assertEqual(module.floor_assignment_failures(result), [])

    def test_assignment_detaches_shared_material_and_preserves_other_slots(self):
        module = self.module()
        shared = SimpleNamespace(name='shared_wood')
        objects = []
        for name in ('shell_internal_wall_01','interior_door_leaf_01','interior_door_frame_01_0','frame__window__01','entity__chair__wood'):
            obj = {'entity_id': 'chair' if name.startswith('entity__') else None}
            class Object(dict):
                pass
            obj = Object(obj)
            obj.name = name
            obj.type = 'MESH'
            obj.material_slots = [SimpleNamespace(material=shared)]
            objects.append(obj)
        bpy = SimpleNamespace(context=SimpleNamespace(scene=SimpleNamespace(objects=objects)))
        with tempfile.TemporaryDirectory() as tmp:
            texture = Path(tmp)/'texture.png'
            texture.write_bytes(b'texture')
            channels = {key: {'source_path':str(texture),'sha256':module.sha256(texture)} for key in ('baseColor','roughness')}
            roles = {role:{'material_id':role if role=='interior_wall' else 'door_wood', 'family_id':role if role=='interior_wall' else 'wood_family',
                           'channels':channels, 'texture_scale_m':[2,2], 'uv_policy':'world_box_metres'} for role in module.ROLES}
            manifest = {'scene_id':'scene', 'roles':roles, 'assignments':[]}
            with patch.object(module, '_build_material', side_effect=lambda bpy,original,role,spec,renderer: SimpleNamespace(name=role)):
                result = module.apply_structural_materials(bpy,manifest,{o.name for o in objects if not o.get('entity_id')},None,lambda material:{'signature_sha256':material.name})
            self.assertEqual(len(result['assignments']),3)
            self.assertIs(objects[3].material_slots[0].material, shared)
            self.assertIs(objects[4].material_slots[0].material, shared)
            self.assertNotEqual(objects[0].material_slots[0].material.name, objects[1].material_slots[0].material.name)
            self.assertTrue(result['application']['passed'])
            objects.pop(2)
            with patch.object(module, '_build_material', side_effect=lambda bpy,original,role,spec,renderer: SimpleNamespace(name=role)):
                absent = module.apply_structural_materials(bpy,manifest,{o.name for o in objects if not o.get('entity_id')},None,lambda material:{'signature_sha256':material.name})
            self.assertEqual(absent['application']['target_absent_roles'],['door_frame'])
            self.assertFalse(absent['application']['all_declared_roles_applied'])
            for required_role in ('interior_wall','door_leaf'):
                removed = [obj for obj in objects if module.structural_role(obj.name,'shared_wood') != required_role]
                limited = SimpleNamespace(context=SimpleNamespace(scene=SimpleNamespace(objects=removed)))
                with patch.object(module, '_build_material', side_effect=lambda bpy,original,role,spec,renderer: SimpleNamespace(name=role)):
                    with self.assertRaises(ValueError):
                        module.apply_structural_materials(limited,manifest,{o.name for o in removed if not o.get('entity_id')},None,lambda material:{'signature_sha256':material.name})

    def test_changed_texture_or_mismatched_door_family_fails(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            texture = Path(tmp)/'texture.png'
            texture.write_bytes(b'texture')
            channels = {key:{'source_path':str(texture),'sha256':module.sha256(texture)} for key in ('baseColor','roughness')}
            roles = {role:{'material_id':'same','family_id':'same','channels':channels,'texture_scale_m':[2,2]} for role in module.ROLES}
            manifest = {'roles':roles}
            module.validate_material_manifest(manifest)
            roles['door_frame']['family_id']='different'
            with self.assertRaises(ValueError):
                module.validate_material_manifest(manifest)
            roles['door_frame']['family_id']='same'
            texture.write_bytes(b'corrupt')
            with self.assertRaises(ValueError):
                module.validate_material_manifest(manifest)

    def test_package_preserves_exact_manifest_assignments_and_texture_hashes(self):
        sys.path.insert(0, str(CODE.parent.parent / 'physics_isaac'))
        import rhg_visual_scene_package_v16_60 as package
        module = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            scene = Path(tmp)
            texture = scene / 'original.png'
            texture.write_bytes(b'original texture')
            channels = {key:{'source_path':str(texture),'sha256':module.sha256(texture)} for key in ('baseColor','roughness')}
            roles = {role:{'material_id':'same','family_id':'same','channels':channels,'texture_scale_m':[2,2],
                           'uv_policy':'world_box_metres'} for role in module.ROLES}
            assignments = [{'object_name':'interior_door_leaf_01','role':'door_leaf','material_slot_index':0,'surface_id':'leaf'}]
            selected = {'roles':roles,'assignments':assignments,'application':{'passed':True,'assignment_sha256':'identity'}}
            path = scene / 'structural_material_manifest.json'
            path.write_text(json.dumps(selected))
            original_bytes = path.read_bytes()
            composition = {'structural_material_manifest':{'path':path.name,'sha256':module.sha256(path)}}
            (scene/'composition_manifest.runtime.json').write_text(json.dumps(composition))
            materials, record = package.package_structural_material_manifest(scene,composition)
            contract = {'materials':materials,'structural_material_manifest':record}
            self.assertEqual(package.structural_contract_issues(scene,contract), [])
            self.assertEqual(path.read_bytes(),original_bytes)
            self.assertEqual(record['assignments'],assignments)
            materials['door_leaf']['channels']['baseColor']['color_space']='unexpected_override'
            self.assertTrue(package.structural_contract_issues(scene,contract))
            del materials['door_leaf']['channels']['baseColor']['color_space']
            packed = scene / materials['door_leaf']['channels']['baseColor']['package_path']
            packed.write_bytes(b'corrupt')
            self.assertTrue(package.structural_contract_issues(scene,contract))
            import rhg_author_textured_collision_visual_usd_v16_53 as usd
            with self.assertRaisesRegex(ValueError,'Selected structural USD contract failed'):
                usd.author_structural_materials(None,scene,contract,None)

    def test_usd_consumer_resolves_persisted_object_role_without_furniture_heuristics(self):
        sys.path.insert(0, str(CODE.parent.parent / 'physics_isaac'))
        import rhg_author_textured_collision_visual_usd_v16_53 as usd
        class Prim:
            def __init__(self,path): self.path=path
            def GetPath(self): return self.path
            def GetAttribute(self,name): return None
            def GetParent(self): return None
        contract = {'structural_material_manifest':{'assignments':[{'object_name':'interior_door_leaf_01','role':'door_leaf'}]}}
        self.assertEqual(usd.selected_structural_role_for_prim(Prim('/World/interior_door_leaf_01/Mesh'),contract),'door_leaf')
        self.assertIsNone(usd.selected_structural_role_for_prim(Prim('/World/entity__wooden_cabinet/Mesh'),contract))


if __name__ == '__main__':
    unittest.main()
