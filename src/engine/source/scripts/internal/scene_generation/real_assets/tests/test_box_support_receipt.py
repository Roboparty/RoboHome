import ast
from pathlib import Path
import unittest
import math
from types import SimpleNamespace as NS


class BoxSupportReceiptTests(unittest.TestCase):
    def test_usd_uv_uses_supported_index_aware_flattening(self):
        source=Path(__file__).resolve().parents[1]/'diagnostics/validate_structural_usd_blender.py'
        tree=ast.parse(source.read_text())
        attributes=[node.attr for node in ast.walk(tree) if isinstance(node,ast.Attribute)]
        self.assertIn('ComputeFlattened',attributes)
        self.assertNotIn('GetFlattened',attributes)
        self.assertIn('Vec2f',attributes)

    def test_terminal_failure_preserves_detailed_receipt(self):
        source=Path(__file__).resolve().parents[1]/'diagnostics/validate_structural_usd_blender.py'
        tree=ast.parse(source.read_text())
        function=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='failure_receipt')
        import tempfile,json
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            receipt=root/'selected_structural_usd_validation.json'
            detailed={'passed':False,'failures':[{'reason':'geometry_changed'}],'selected_mesh_count':67}
            receipt.write_text(json.dumps(detailed))
            namespace={'ROOT':root,'json':json,'sys':NS(__excepthook__=lambda *args:None)}
            exec(compile(ast.Module(body=[function],type_ignores=[]),str(source),'exec'),namespace)
            namespace['failure_receipt'](RuntimeError,RuntimeError('terminal failure'),None)
            self.assertEqual(json.loads(receipt.read_text()),detailed)

    def test_unused_mapping_is_ignored_and_wrong_active_mapping_fails(self):
        source=Path(__file__).resolve().parents[1]/'diagnostics/validate_structural_usd_blender.py'
        tree=ast.parse(source.read_text())
        functions=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in ('active_pbr_nodes','mapping_scale_matches')]
        namespace={'math':math}
        exec(compile(ast.Module(body=functions,type_ignores=[]),str(source),'exec'),namespace)
        def node(kind):
            value=NS(bl_idname=kind,inputs={})
            value.as_pointer=lambda:id(value)
            return value
        def link(target,socket,origin,name='Color'):target.inputs[socket]=NS(links=[NS(from_node=origin,from_socket=NS(name=name))])
        unused=node('ShaderNodeMapping');unused.scale=(1,1,1)
        active=node('ShaderNodeMapping');active.scale=(3.3333332538604736,)*3
        geometry=node('ShaderNodeNewGeometry');link(active,'Vector',geometry,'Position')
        images=[node('ShaderNodeTexImage') for _ in range(3)]
        for image in images:link(image,'Vector',active)
        normal=node('ShaderNodeNormalMap');link(normal,'Color',images[2])
        bsdf=node('ShaderNodeBsdfPrincipled')
        for socket,origin in zip(('Base Color','Roughness','Normal'),(images[0],images[1],normal)):link(bsdf,socket,origin)
        output=node('ShaderNodeOutputMaterial');output.is_active_output=True;link(output,'Surface',bsdf)
        selected=namespace['active_pbr_nodes']([unused,active,*images,normal,bsdf,output])
        self.assertIs(selected[2],active)
        self.assertTrue(namespace['mapping_scale_matches'](selected[2].scale,(1/.3,)*3))
        active.scale=(1,1,1)
        self.assertFalse(namespace['mapping_scale_matches'](selected[2].scale,(1/.3,)*3))
        wrappers=[NS(bl_idname=active.bl_idname,inputs=active.inputs,as_pointer=active.as_pointer) for _ in images]
        for image,wrapper in zip(images,wrappers):link(image,'Vector',wrapper)
        self.assertIs(namespace['active_pbr_nodes']([unused,active,*images,normal,bsdf,output])[2],wrappers[0])
        different=node('ShaderNodeMapping');different.inputs=active.inputs
        link(images[-1],'Vector',different)
        with self.assertRaisesRegex(ValueError,'share one Mapping'):
            namespace['active_pbr_nodes']([unused,active,*images,normal,bsdf,output])

    def test_mapping_scale_float32_tolerance_rejects_real_difference(self):
        source=Path(__file__).resolve().parents[1]/'diagnostics/validate_structural_usd_blender.py'
        tree=ast.parse(source.read_text())
        function=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='mapping_scale_matches')
        namespace={'math':math}
        exec(compile(ast.Module(body=[function],type_ignores=[]),str(source),'exec'),namespace)
        matches=namespace['mapping_scale_matches']
        self.assertTrue(matches((3.3333332538604736,)*3,(1/.3,)*3))
        self.assertFalse(matches((1.,)*3,(1/.3,)*3))
        self.assertFalse(matches((3.334,)*3,(1/.3,)*3))
        self.assertFalse(matches((1.,1.),(1.,1.,1.)))

    def test_official_corner_and_blend_zone_conditions(self):
        source=Path(__file__).resolve().parents[1]/'diagnostics/validate_structural_usd_blender.py'
        tree=ast.parse(source.read_text())
        function=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='box_face_support')
        namespace={}
        exec(compile(ast.Module(body=[function],type_ignores=[]),str(source),'exec'),namespace)
        support=namespace['box_face_support']
        for normal in ((1,0,0),(-1,0,0),(0,1,0),(0,0,-1)):
            self.assertEqual(support(normal),{'near_single_axis':True,'possible_blend_zone':False,'degenerate_normal':False})
        self.assertTrue(support((1,1,0))['possible_blend_zone'])
        self.assertTrue(support((1,1,1))['possible_blend_zone'])
        self.assertFalse(support((1,.1,0))['possible_blend_zone'])
        self.assertFalse(support((1,.1,0))['near_single_axis'])
        self.assertTrue(support((0,0,0))['degenerate_normal'])


if __name__=='__main__':unittest.main()
