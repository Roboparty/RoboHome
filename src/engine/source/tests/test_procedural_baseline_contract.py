
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import unittest
import ast
import json
import os
import sys
import tempfile
import time
from collections import defaultdict
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
GENERATOR = Path(__file__).parents[1] / 'scripts/internal/scene_generation/rhg_task_contract_generate_v16_1p_procedural_pure.py'
BLENDER = GENERATOR.with_name('build_native_shell_blender_v16_1g.py')

def helpers():
    tree = ast.parse(GENERATOR.read_text())
    names = {'prepare_layout_asset_pools', 'enforce_procedural_baseline_contract'}
    module = ast.Module(body=[node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names], type_ignores=[])
    pool = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == 'pool')
    module.body.append(pool)
    namespace = {'Any': object}
    exec(compile(module, str(GENERATOR), 'exec'), namespace)
    return namespace

class ProceduralBaselineContractTests(unittest.TestCase):
    def test_shell_environment_rejects_non_one_metre_door_width(self):
        sys.path.insert(0,str(GENERATOR.parent))
        import run_rhg_v16_21p_procedural_pure_scene_generation as driver
        args = driver.parse_args(['--layout-shell'])
        for value in ('0.8','1.2','nan','inf','invalid',''):
            with self.subTest(value=value), patch.object(driver.base,'build_env',return_value={'RHG_DOOR_WIDTH_M':value}), \
                 patch.object(driver,'asset_library_environment',side_effect=lambda env:env):
                with self.assertRaisesRegex(ValueError,'RHG_DOOR_WIDTH_M.*1.0'):
                    driver.build_env(args)

    def test_production_generator_and_blender_reject_door_width_overrides(self):
        sys.path.insert(0,str(GENERATOR.parent))
        for path,name in ((GENERATOR,'DOOR_WIDTH_M'),(BLENDER,'DOOR_OPENING_WIDTH_M')):
            tree = ast.parse(path.read_text())
            statements = [node for node in tree.body
                          if isinstance(node,ast.ImportFrom) and node.module == 'real_assets.runtime_configuration'
                          or isinstance(node,ast.Assign) and any(isinstance(target,ast.Name) and target.id == name for target in node.targets)]
            module = compile(ast.Module(body=statements,type_ignores=[]),str(path),'exec')
            for value in (None,'1.0','1.000','0.8','1.2','nan','inf','invalid',''):
                with self.subTest(path=path.name,value=value), patch.dict(os.environ,{'RHG_ASSET_SELECTION_POLICY':'content_diverse_v1'},clear=True):
                    if value is not None:
                        os.environ['RHG_DOOR_WIDTH_M'] = value
                    namespace = {'os':os}
                    if value in (None,'1.0','1.000'):
                        exec(module,namespace)
                        self.assertEqual(namespace[name],1.0)
                    else:
                        with self.assertRaisesRegex(ValueError,'RHG_DOOR_WIDTH_M.*1.0'):
                            exec(module,namespace)

    def test_shell_cli_declares_mode_and_omits_render_steps(self):
        sys.path.insert(0,str(GENERATOR.parent))
        import run_rhg_v16_21p_procedural_pure_scene_generation as driver
        args = driver.parse_args(['--layout-shell'])
        self.assertTrue(args.layout_shell)
        self.assertTrue(args.skip_render)
        self.assertEqual([name for name,_ in driver.build_step_plan(args)],
                         ['01_generate','02_blender','03_geometry_audit','04_semantic_audit'])
        with patch.object(driver.base,'build_env',return_value={}), \
             patch.object(driver,'asset_library_environment',side_effect=lambda env:env):
            self.assertEqual(driver.build_env(args)['RHG_BUILD_LAYOUT_SHELL'],'1')
            self.assertEqual(driver.build_env(driver.parse_args(['--skip-render']))['RHG_BUILD_LAYOUT_SHELL'],'0')

    def test_shell_build_keeps_layout_and_architecture_without_furniture_or_proxies(self):
        tree = ast.parse(BLENDER.read_text())
        node = next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name == 'build_one')
        events = []
        def event(name,result=None):
            def call(*args,**kwargs):
                events.append(name)
                return result
            return call
        fake_scene = type('FakeScene',(dict,),{})()
        fake_scene.objects = []
        fake_bpy = SimpleNamespace(context=SimpleNamespace(scene=fake_scene),
            ops=SimpleNamespace(wm=SimpleNamespace(save_as_mainfile=event('save'))))
        namespace = {'Path':Path,'Any':object,'json':json,'os':os,'time':time,'defaultdict':defaultdict,
            'base':SimpleNamespace(comp=SimpleNamespace(_clear=event('clear'),_import_entity=event('source_import',{}))),
            'V8_MATS':{},'bpy':fake_bpy,'RENDER_IMPORT_FAILURE_FALLBACK':False}
        for name in ('configure_render','setup_collections','add_base_outline_v8','add_floor_v8',
                     'add_topology_walls','add_metric_portal_details_v9','add_full_house_top_plate_v16_21p',
                     'add_collision_proxies','setup_camera','add_procedural_entity'):
            namespace[name] = event(name,{})
        namespace['add_topology_walls'] = event('add_topology_walls',{'doorway_projection':{}})
        namespace['create_floor_slab'] = event('create_floor_slab',(None,{}))
        namespace['audit_floor_slab'] = event('audit_floor_slab',{})
        namespace['write_floor_slab_evidence'] = event('write_floor_slab_evidence',{})
        namespace['room_floor_material'] = lambda room_type: None
        exec(compile(ast.Module(body=[node],type_ignores=[]),str(BLENDER),'exec'),namespace)
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'RHG_BUILD_LAYOUT_SHELL':'1','RHG_SKIP_RENDER':'1'}):
            manifest = {'scene_id':'scene','floor_plan':{'rooms':[{'room_id':'living'}]},
                        'entities':[{'entity_id':'sofa','role':'sofa','room_id':'living','procedural_kind':'sofa'},
                                    {'entity_id':'bed','role':'bed','room_id':'bedroom','asset_id':'real:bed'}]}
            path = Path(tmp)/'composition_manifest.runtime.json'
            path.write_text(json.dumps(manifest))
            report = namespace['build_one'](path)
            self.assertTrue(report['passed'])
            self.assertEqual(report['baseline_mode'],'layout_shell_v1')
            self.assertEqual(report['schema'],'rhg.layout_shell_blender_report.v1')
            self.assertEqual(report['layout_entity_ids'],['sofa','bed'])
            self.assertEqual(report['input_entity_count'],0)
            self.assertEqual(report['imported_count'],0)
            self.assertEqual(report['measurements'],[])
            self.assertEqual(fake_scene['rhg_baseline_mode'],'layout_shell_v1')
            self.assertEqual(json.loads(path.read_text()),manifest)
            self.assertNotIn('add_procedural_entity',events)
            self.assertNotIn('source_import',events)
            self.assertNotIn('add_collision_proxies',events)
            for name in ('create_floor_slab','audit_floor_slab','add_topology_walls','add_metric_portal_details_v9',
                         'add_full_house_top_plate_v16_21p','setup_camera',
                         'write_floor_slab_evidence','save'):
                self.assertIn(name,events)

    def test_dining_slots_retain_procedural_candidates(self):
        ns = helpers()
        ns['PROCEDURAL_ALGORITHM_ONLY'] = True
        chair = {'asset_id': 'procedural:chair', 'procedural_kind': 'dining_chair'}
        table = {'asset_id': 'procedural:table', 'procedural_kind': 'dining_table'}
        builder = SimpleNamespace(pools={'dining_chair': [chair], 'dining_table': [table]})
        self.assertEqual(ns['pool'](builder, 'real_dining_chair'), [chair])
        self.assertEqual(ns['pool'](builder, 'dining_table_real'), [table])

    def test_procedural_mode_never_reads_real_catalog(self):
        ns = helpers()
        ns.update(PROCEDURAL_ALGORITHM_ONLY=True, procedural_fallback_asset_pools=lambda : {'cabinet': [{}]})

        def forbidden(*args):
            raise AssertionError('real catalog accessed')
        ns.update(load_asset_pools_v16_13=forbidden, inject_room_conditioned_asset_pools_v16_20=forbidden, apply_asset_semantic_contract_overlay_v16_17=forbidden)
        (pools, report) = ns['prepare_layout_asset_pools']()
        assert pools == {'cabinet': [{}]}
        assert report['real_catalog_scan'] is False

    def test_final_boundary_preserves_layout_and_supported_slots(self):
        ns = helpers()
        ns.update(build_scene_manifest_v16=lambda m: {'entities': m['entities']}, build_benchmark_episode_v16=lambda m: {'ok': True})
        entity = {'entity_id': 'upper', 'role': 'cabinet', 'dimensions_m': [1.45, 0.34, 0.7], 'center_xy_m': [2.862, 13.404], 'base_z_m': 1.38, 'yaw_deg': -180, 'layout_slot_id': 'kitchen_upper_cabinet', 'supported_by': 'counter', 'replaces_procedural_kind': 'kitchen_upper_cabinet', 'asset_id': 'real', 'runtime_path': _fixture_path('nas/real.glb'), 'canonical_path': _fixture_path('nas/real.glb')}
        manifest = {'entities': [dict(entity)]}
        ns['enforce_procedural_baseline_contract'](manifest)
        converted = manifest['entities'][0]
        for key in ('dimensions_m', 'center_xy_m', 'base_z_m', 'yaw_deg', 'layout_slot_id', 'supported_by', 'role'):
            assert converted[key] == entity[key]
        assert converted['procedural_kind'] == 'kitchen_upper_cabinet'
        assert not converted.get('runtime_path')
        assert converted['asset_id'].startswith('procedural:')
        assert manifest['procedural_baseline_contract']['converted_entity_count'] == 1
