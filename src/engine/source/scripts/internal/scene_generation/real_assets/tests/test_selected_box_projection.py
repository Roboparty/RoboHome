"""Six signed-face reference values from Cycles image BOX mapping."""
import ast
from pathlib import Path
import unittest


class BoxProjectionTests(unittest.TestCase):
    def test_selected_manifest_preserves_geometry_legacy_still_generates_caps(self):
        source=Path(__file__).resolve().parents[3]/'physics_isaac/rhg_author_textured_collision_visual_usd_v16_53.py'
        tree=ast.parse(source.read_text())
        function=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='author_structural_materials')
        assignment=next(node for node in function.body if isinstance(node,ast.Assign) and any(isinstance(target,ast.Name) and target.id=='ceiling_caps' for target in node.targets))
        expression=compile(ast.Expression(body=assignment.value),str(source),'eval')
        calls=[]
        context={'stage':None,'scene_dir':None,'modules':None,'manifest':{},
                 'ensure_ceiling_caps':lambda *args,**kwargs:calls.append(kwargs) or {'status':'generated'}}
        context['contract']={'structural_material_manifest':{'sha256':'verified'}}
        self.assertEqual(eval(expression,context)['status'],'preserved_existing_geometry')
        self.assertEqual(calls,[])
        context['contract']={}
        self.assertEqual(eval(expression,context)['status'],'generated')
        self.assertEqual(len(calls),1)

    def test_signed_faces_and_anisotropic_physical_scale(self):
        source=Path(__file__).resolve().parents[3]/'physics_isaac/rhg_author_textured_collision_visual_usd_v16_53.py'
        tree=ast.parse(source.read_text())
        function=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='selected_box_uv')
        namespace={}
        exec(compile(ast.Module(body=[function],type_ignores=[]),str(source),'exec'),namespace)
        project=namespace['selected_box_uv']
        cases=[((1,0,0),(.75,1.25)),((-1,0,0),(.25,1.25)),
               ((0,1,0),(.5,1.25)),((0,-1,0),(.5,1.25)),
               ((0,0,1),(.25,.5)),((0,0,-1),(.75,.5))]
        for normal,expected in cases:
            with self.subTest(normal=normal):self.assertEqual(project((1,3,5),normal,(2,4)),expected)
        self.assertNotEqual(project((.4,.8,1),(0,1,0),(2,4)),project((.4,.8,1),(0,-1,0),(2,4)))


if __name__=='__main__':unittest.main()
