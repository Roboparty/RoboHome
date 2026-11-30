import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

NATIVE=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0,str(NATIVE))
import structural_material_selection as selection
import structural_material_application as application


class ChildrenWallMaterialTests(unittest.TestCase):
    def select(self,**kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            from PIL import Image
            path=Path(tmp);texture=path/'texture.png';Image.new('RGB',(4,4),(145,171,205)).save(texture)
            channel={'source_path':str(texture),'sha256':hashlib.sha256(texture.read_bytes()).hexdigest()}
            def item(name,finish=None):
                return dict(material_id=name,asset_id=name,family_id=name,material_revision=name,
                            channels={key:channel for key in ('baseColor','normal','roughness')},
                            texture_scale_m=[.3,.3],normal_convention='OpenGL',
                            source_provenance={'surface_finish':finish or 'wall_finish'})
            catalog={'pools':{'interior_wall':[item('plain'),item('cloth','fabric_wallcloth_appearance')],
                              'door_family':[item('wood')],'floor_dry':[item('floor')]}}
            (path/'catalog.json').write_text(json.dumps(catalog))
            plan={'rooms':[dict(room_id='master',room_type='master_bedroom',bounds_m=[0,0,4,4]),
                           dict(room_id='guest',room_type='guest_bedroom',bounds_m=[4,0,7,4])]}
            return selection.select_structural_materials(path/'catalog.json','scene',7,{},floor_plan=plan,**kwargs)

    def test_secondary_room_uses_verified_wallcloth_role(self):
        result=self.select()
        self.assertIn('guest',result.get('room_wall_roles',{}))
        role=result['room_wall_roles']['guest']
        self.assertEqual(result['roles'][role]['material_id'],'cloth')
        self.assertEqual(result['room_wall_bounds']['guest'],[4,0,7,4])
        self.assertIn('children',result['roles'][role]['selection_reason'])
        self.assertIn(result['roles'][role]['channels']['baseColor']['sha256'],
                      result['source_dependency_sha256'].values())

    def test_explicit_whole_house_wall_pin_wins(self):
        result=self.select(wall_material_id='plain')
        self.assertFalse(result.get('room_wall_roles'))
        self.assertEqual(result['roles']['interior_wall']['material_id'],'plain')

    def test_face_assignment_is_inward_only_and_bounded(self):
        classify=getattr(application,'room_wall_face_role',None)
        self.assertIsNotNone(classify,'room-scoped wall surface assignment missing')
        manifest={'room_wall_roles':{'guest':'interior_wall__room__guest'},
                  'room_wall_bounds':{'guest':[4,0,7,4]}}
        self.assertEqual(classify(manifest,(4.1,2,1),(1,0,0)),'interior_wall__room__guest')
        self.assertIsNone(classify(manifest,(4.1,2,1),(-1,0,0)))
        self.assertIsNone(classify(manifest,(4.1,5,1),(1,0,0)))
        self.assertIsNone(classify(manifest,(5,2,3),(0,0,1)))


if __name__=='__main__':unittest.main()
