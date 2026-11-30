import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

PATH = Path(__file__).resolve().parents[1] / 'usd_material_compat.py'


class MaterialCompatibilityTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('compat', PATH)
        self.compat = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.compat)

    def test_unknown_template_rejected(self):
        with self.assertRaises(ValueError):
            self.compat.template_family('export material mystery() = material();')

    def test_reviewed_mbase_schema_retains_gloss_selectors_and_rejects_unknown_inputs(self):
        text='IsBaseColorTex BaseColor_UVA IsGlossTex Gloss_UVA EmissiveIntensity ::OmniUe4Base( float OpacityMask_mdl = 1.0;'
        self.assertEqual(self.compat.template_family(text),'ue4_mbase_gloss')
        self.compat.validate_parameters('ue4_mbase_gloss',{'IsGlossTex':1.,'Gloss_Color':[.8,.8,.8,1.],'BaseColor_UVA':[1.,1.,0.,0.]},text)
        with self.assertRaises(ValueError):
            self.compat.validate_parameters('ue4_mbase_gloss',{'UnexpectedTransmission':.5},text)
        with self.assertRaises(ValueError):
            self.compat.validate_parameters('ue4_mbase_gloss',{'Gloss_UVA':[1.,2.]},text)

    def test_mbase_constant_channels_and_inactive_texture_do_not_become_flat_repair(self):
        compat=self.compat
        class Trace(compat.Builder):
            def __init__(self):
                self.authored={}
                self.defaults={'PolygonOffset':0.,'IsNormalTex':0.,'EmissiveIntensity':0.}
                for channel,value in [('BaseColor',[.2,.4,.6,1.]),('Metallic',[.3,.3,.3,1.]),('Specular',[.7,.7,.7,1.]),('Gloss',[.8,.8,.8,1.]),('Emissive',[1.,0.,0.,1.])]:
                    self.defaults['Is'+channel+'Tex']=0.
                    self.defaults[channel+'_Color']=value
                self.values={}
            def apply(self,channel,value):self.values[channel]=value
            def math(self,operation,a,b=0):return 1-b
            def combine(self,x,y,z=0):return (x,y,z)
            def vector(self,operation,a,b):return tuple(v*b for v in a[:3])
            def texture(self,*args):raise AssertionError('inactive image branch was evaluated')
        builder=Trace()
        builder.mbase_channels()
        self.assertEqual(builder.values['Color'],(.2,.4,.6,1.))
        self.assertAlmostEqual(builder.values['Roughness'][0],.2)
        self.assertEqual(builder.values['Metallic'][0],.3)
        builder.defaults['EmissiveIntensity']=2.
        builder.mbase_channels()
        self.assertEqual(builder.values['Emission'],(2.,0.,0.,1.))

    def test_authored_override_and_exact_default(self):
        defaults = self.compat.parse_defaults('float RoughnessFloat = 0.35\nfloat4 ColorColor = float4(0.1,0.2,0.3,1.0)')
        self.assertEqual(defaults['RoughnessFloat'], .35)
        self.assertEqual(defaults['ColorColor'], [.1,.2,.3,1.])
        self.assertEqual(self.compat.require_value('RoughnessFloat', {'RoughnessFloat': .7}, defaults), .7)
        with self.assertRaises(ValueError):
            self.compat.require_value('Missing', {}, defaults)

    def test_missing_active_texture_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                self.compat.resolve_texture({'path': 'missing.png'}, Path(tmp) / 'shader.mdl')

    def test_unknown_active_parameter_rejected(self):
        with self.assertRaises(ValueError):
            self.compat.validate_parameters('ue4_texture_lerp', {'transmission': .5}, 'float OpacityMask_mdl = 1.0;')

    def test_same_parameter_schema_different_operations_rejected(self):
        with self.assertRaises(ValueError):
            self.compat.validate_shader_operations('ue4_texture_lerp', 'let { float Roughness_mdl = 1 - Roughness_Color; }', {})

    def test_relative_mdl_helpers_recursively_hashed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / 'template.mdl').write_text('using .::Base import *;')
            (root / 'Base.mdl').write_text('using ::Function import *;')
            (root / 'Function.mdl').write_text('mdl 1.6;')
            dependencies = self.compat.mdl_dependencies(root / 'template.mdl')
            self.assertEqual(set(dependencies), {str(root / name) for name in ('template.mdl', 'Base.mdl', 'Function.mdl')})
            (root / 'Function.mdl').unlink()
            with self.assertRaises(FileNotFoundError):
                self.compat.mdl_dependencies(root / 'template.mdl')

    def test_mdl_program_resolution_and_namespaced_import_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            (root/'nvidia').mkdir()
            (root/'OmniPBR.mdl').write_text('import OmniPBR_ClearCoat::*; import ::nvidia::core_definitions::file_texture;')
            (root/'OmniPBR_ClearCoat.mdl').write_text('import ::math::*; // using absolute import *;')
            (root/'nvidia/core_definitions.mdl').write_text('mdl 1.7;')
            with patch.dict('os.environ',{'RHG_MDL_SEARCH_PATH':str(root)}):
                program=self.compat.resolve_mdl_program({'path':'OmniPBR.mdl'},root/'source.usd')
                deps=self.compat.mdl_dependencies(program)
            self.assertEqual(set(deps),{str(root/name) for name in ('OmniPBR.mdl','OmniPBR_ClearCoat.mdl','nvidia/core_definitions.mdl')})
            with self.assertRaisesRegex(FileNotFoundError,'MDL program dependency missing'):
                self.compat.resolve_mdl_program({'path':'Absent.mdl'},root/'source.usd')


if __name__ == '__main__':
    unittest.main()
