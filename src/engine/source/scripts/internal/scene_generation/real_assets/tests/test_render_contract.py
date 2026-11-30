
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import importlib.util
import pathlib
import tempfile
import unittest
import hashlib
from types import SimpleNamespace

MODULE = pathlib.Path(__file__).resolve().parents[1] / 'blender_replace_render.py'


class RenderContractTests(unittest.TestCase):
    def test_import_progress_is_compact_without_mutating_durable_measurements(self):
        record={'entity_id':'one','asset_id':'real:one','dimensions_m':[1,2,3],
                'mesh_source_mappings':[{'vertices':list(range(1000))}],'world_bbox_m':[[0,0,0],[1,2,3]]}
        from unittest.mock import patch
        with patch.object(self.adapter,'write_json') as write:
            self.adapter.write_import_progress(pathlib.Path(_fixture_path('unused')),{'entity_id':'next'},[record])
        progress=write.call_args.args[1]
        self.assertEqual(progress['completed_measurement_count'],1)
        self.assertEqual(progress['entity_id'],'next')
        self.assertNotIn('completed_measurements',progress)
        self.assertNotIn('mesh_source_mappings',progress)
        self.assertEqual(len(record['mesh_source_mappings'][0]['vertices']),1000)

    def test_support_progress_normal_and_failure_keep_full_measurements_only_in_failure_audit(self):
        import json
        import sys
        from unittest.mock import patch
        class IdentityMatrix:
            def __matmul__(self,value):
                return value
        for failure in (False,True):
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as tmp:
                scene=pathlib.Path(tmp)
                parent={'entity_id':'parent','asset_id':'real:parent','world_bbox_m':[[0,0,0],[1,1,.5]],
                        'visual_footprint_polygon_xy_m':[[0,0],[1,0],[1,1],[0,1]]}
                child={'entity_id':'child','asset_id':'real:child','world_bbox_m':[[.1,.1,.5],[2,.8,1.5]],
                       'mesh_object_names':['child_mesh'],'mesh_source_mappings':[{'materials':[{'full_evidence':list(range(1000))}]}]}
                points=([1.1,.2],[1.3,.2],[1.3,.4]) if failure else ([.2,.2],[.3,.2],[.3,.4])
                mesh=SimpleNamespace(matrix_world=IdentityMatrix(),data=SimpleNamespace(vertices=[
                    SimpleNamespace(co=SimpleNamespace(x=x,y=y,z=.5)) for x,y in points]))
                bpy=SimpleNamespace(data=SimpleNamespace(objects={'child_mesh':mesh}))
                composition={'entities':[parent,dict(child,supported_by_entity_id='parent')]}
                measurements=[parent,child]
                comp=SimpleNamespace(_polygon_hull=lambda points:points)
                timer=self.adapter.AssemblyTiming()
                def audit(args=None):
                    return self.adapter.audit_actual_support(bpy,comp,composition,measurements,scene,timer)
                with patch.object(self.adapter,'write_json',wraps=self.adapter.write_json) as write:
                    if failure:
                        argv=['adapter','--scene',str(scene),'--baseline-scene',_fixture_path('unused'),
                              '--helpers-dir',_fixture_path('unused'),'--render-module',_fixture_path('unused')]
                        with patch.object(sys,'argv',argv),patch.object(self.adapter,'run',side_effect=audit):
                            with self.assertRaises(self.adapter.ActualSupportError):
                                self.adapter.main()
                    else:
                        audit()
                progress=json.loads((scene/'import_progress.json').read_text())
                self.assertEqual(progress['stage'],'support_audit')
                self.assertEqual(progress['entity_id'],'child')
                self.assertEqual(progress['completed_measurement_count'],2)
                self.assertEqual(progress['result'],'failed' if failure else 'passed')
                for call in write.call_args_list:
                    if call.args[0].name=='import_progress.json':
                        self.assertNotIn('completed_measurements',call.args[1])
                        self.assertNotIn('mesh_source_mappings',json.dumps(call.args[1]))
                full_writes=[call for call in write.call_args_list if call.args[0].name=='real_asset_import_audit.json']
                self.assertEqual(len(full_writes),1 if failure else 0)
                if failure:
                    full=scene/'real_asset_import_audit.json'
                    evidence=json.loads(full.read_text())
                    self.assertEqual(evidence['measurements'],measurements)
                    self.assertEqual(progress['support_diagnostic'],evidence['support_diagnostic'])
                    self.assertEqual(progress['full_audit']['sha256'],hashlib.sha256(full.read_bytes()).hexdigest())
                self.assertEqual(len(child['mesh_source_mappings'][0]['materials'][0]['full_evidence']),1000)

    def test_all_profiles_publish_once_after_packing_without_pre_render_save(self):
        import ast
        tree=ast.parse(MODULE.read_text())
        run=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='run')
        saves=[node for node in ast.walk(run) if isinstance(node,ast.Call) and ast.unparse(node.func)=='bpy.ops.wm.save_as_mainfile']
        self.assertEqual(len(saves),1)
        published=next(node for node in run.body if isinstance(node,ast.Assign) and isinstance(node.value,ast.Call)
                       and ast.unparse(node.value.func)=='publish_saved_blend')
        self.assertIn(saves[0],list(ast.walk(published)))
        self.assertFalse(next(keyword.value.value for keyword in saves[0].keywords if keyword.arg=='relative_remap'))
        pack_index=next(index for index,node in enumerate(run.body) if isinstance(node,ast.For) and ast.unparse(node.iter)=='active_images' and 'image.pack()' in ast.unparse(node))
        self.assertGreater(run.body.index(published),pack_index)

    def test_saved_renderer_profile_contract(self):
        spec = importlib.util.spec_from_file_location('saved_renderer', MODULE.with_name('render_saved_scene.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        specs = [{'name': 'diagnostic_top'}, {'name': 'diagnostic_oblique'}, {'name': 'room'}]
        self.assertEqual(module.select_profile_specs(specs, 'overview'), specs[:2])
        self.assertEqual(module.select_profile_specs(specs, 'diagnostic'), specs)
        self.assertEqual(module.select_profile_specs(specs, 'none'), [])
        self.assertEqual(module.select_profile_specs(
            specs, 'diagnostic', ['room', 'diagnostic_top']), [specs[2], specs[0]])
        with self.assertRaisesRegex(ValueError, 'missing.*available'):
            module.select_profile_specs(specs, 'diagnostic', ['missing'])
        with self.assertRaises(ValueError):
            module.select_profile_specs(specs[1:], 'overview')

    def test_saved_renderer_falls_back_when_living_room_view_is_unavailable(self):
        spec = importlib.util.spec_from_file_location('saved_renderer', MODULE.with_name('render_saved_scene.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        specs = [{'name': 'diagnostic_top'}, {'name': 'diagnostic_bedroom_human_view'}]
        self.assertEqual(
            module.resolve_view_fallbacks(
                specs, 'presentation', ['diagnostic_living_human_view']),
            (['diagnostic_bedroom_human_view'],
             {'diagnostic_living_human_view': 'diagnostic_bedroom_human_view'}))

    def test_overview_outputs_and_acceptance_do_not_require_window_closeup(self):
        from presentation_windows import overview_output_paths,overview_views_valid
        outputs=overview_output_paths(_fixture_path('scene'),'house')
        self.assertEqual([p.name for p in outputs],['house_diagnostic_top.png','house_diagnostic_oblique.png'])
        views=[{'name':'diagnostic_top','projection':'ORTHO'},
               {'name':'diagnostic_oblique','projection':'ORTHO'}]
        self.assertTrue(overview_views_valid(views,{'records':[{'window_id':'present'}]}))
        self.assertFalse(overview_views_valid(views[:1],{'records':[]}))
        self.assertFalse(overview_views_valid([views[0],{'name':'diagnostic_window_scenery','projection':'PERSP'}]))

    def test_saved_renderer_rejects_black_or_wrong_sized_images(self):
        spec = importlib.util.spec_from_file_location('saved_renderer', MODULE.with_name('render_saved_scene.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        image = SimpleNamespace(size=[2, 1], pixels=[0, 0, 0, 1, 0, 0, 0, 1])
        removed = []
        bpy = SimpleNamespace(data=SimpleNamespace(images=SimpleNamespace(load=lambda *a, **k: image, remove=removed.append)))
        with self.assertRaises(ValueError):
            module.image_evidence(bpy, pathlib.Path('black.png'), 2, 1)
        image.pixels = [0, .1, .2, 1, .2, .3, .4, 1]
        self.assertTrue(module.image_evidence(bpy, pathlib.Path('valid.png'), 2, 1)['decoded'])
        with self.assertRaises(ValueError):
            module.image_evidence(bpy, pathlib.Path('wrong.png'), 3, 1)
        self.assertEqual(len(removed), 3)

    def setUp(self):
        spec = importlib.util.spec_from_file_location('adapter', MODULE)
        self.adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.adapter)

    def test_missing_manifests_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                self.adapter.load_contract(pathlib.Path(tmp))

    def test_procedural_entity_rejected(self):
        with self.assertRaises(ValueError):
            self.adapter.validate_entities([{'entity_id': 'x', 'asset_id': 'procedural:chair'}])

    def test_hash_identity_is_strict(self):
        with tempfile.TemporaryDirectory() as tmp:
            asset = pathlib.Path(tmp) / 'asset.glb'
            asset.write_bytes(b'original')
            item = {'entity_id': 'x', 'asset_id': 'real', 'canonical_path': str(asset),
                    'asset_sha256': hashlib.sha256(b'original').hexdigest(),
                    'canonical_transform': [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]}
            self.adapter.validate_entities([item])
            asset.write_bytes(b'swapped')
            with self.assertRaises(ValueError):
                self.adapter.validate_entities([item])

    def test_support_requires_footprint_containment(self):
        parent = [[0,0], [1,0], [1,1], [0,1]]
        self.assertTrue(self.adapter.footprint_contains(parent, [[.2,.2], [.8,.2], [.8,.8], [.2,.8]]))
        self.assertFalse(self.adapter.footprint_contains(parent, [[.8,.8], [1.2,.8], [1.2,1.2], [.8,1.2]]))

    def test_overhanging_arm_does_not_replace_contact_base(self):
        tabletop = [[0,0], [1,0], [1,1], [0,1]]
        overhead_arm = [[.2,.2], [1.3,.2], [1.3,.8], [.2,.8]]
        contact_base = [[.3,.3], [.5,.3], [.5,.5], [.3,.5]]
        self.assertFalse(self.adapter.footprint_contains(tabletop, overhead_arm))
        self.assertTrue(self.adapter.footprint_contains(tabletop, contact_base))
        self.assertFalse(self.adapter.footprint_contains(tabletop, [[1.1,.3], [1.3,.3], [1.3,.5], [1.1,.5]]))

    def test_actual_support_failure_retains_mesh_diagnostic_and_original_thresholds(self):
        parent={'entity_id':'renamed_parent','asset_id':'cabinet','world_bbox_m':[[0,0,0],[1,1,.5]],
                'visual_footprint_polygon_xy_m':[[0,0],[1,0],[1,1],[0,1]]}
        child={'entity_id':'renamed_child','asset_id':'tv','world_bbox_m':[[.1,.1,.5],[2,.8,1.5]]}
        item={'entity_id':'renamed_child','asset_id':'tv'}
        with self.assertRaises(self.adapter.ActualSupportError) as caught:
            self.adapter.validate_actual_surface_contact(item,child,parent,[[1.1,.2],[1.3,.2],[1.3,.4]])
        diagnostic=caught.exception.diagnostic
        self.assertEqual(diagnostic['classification'],'layout_pair_incompatible')
        self.assertFalse(diagnostic['global_source_rejection'])
        self.assertEqual(diagnostic['parent_support_contact_gap_m'],0)
        self.assertFalse(diagnostic['support_footprint_contained'])
        self.assertEqual(diagnostic['gap_threshold_m'],.030001)
        self.assertEqual(diagnostic['footprint_tolerance_m'],.005)
        self.adapter.validate_actual_surface_contact(item,child,parent,[[.2,.2],[.3,.2],[.3,.4]])
        child['world_bbox_m'][0][2]=.54
        with self.assertRaises(self.adapter.ActualSupportError):
            self.adapter.validate_actual_surface_contact(item,child,parent,[[.2,.2],[.3,.2],[.3,.4]])

    def test_sink_rim_excludes_high_faucet_cap(self):
        planes = [{'height_m': .2, 'area_m2': .02, 'bbox_m': [[0,0,.2],[1,.5,.2]]},
                  {'height_m': .6, 'area_m2': .004, 'bbox_m': [[.4,.2,.6],[.5,.3,.6]]}]
        self.assertEqual(self.adapter.choose_rim_plane(planes, [0,0,0], [1,.5,.6])['height_m'], .2)

    def test_occluder_segment_and_structural_scope(self):
        self.assertTrue(self.adapter.segment_intersects_bounds([0,0,1.6], [3,0,1], [1,-1,0], [1.2,1,3]))
        self.assertFalse(self.adapter.segment_intersects_bounds([0,0,1.6], [3,0,1], [1,2,0], [1.2,3,3]))
        self.assertFalse(self.adapter.segment_intersects_bounds([0,0,1.6], [3,0,1], [4,-1,0], [4.2,1,3]))
        self.assertTrue(self.adapter.structural_occluder_name('glass__window__bath__e'))
        self.assertFalse(self.adapter.structural_occluder_name('entity__bath__sink__01'))
        self.assertFalse(self.adapter.structural_occluder_name('floor_plank__bath__01'))

    def test_negative_determinant_only_verified_counter_variant(self):
        item = {'canonical_transform': [-1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1], 'uniform_scale': 1,
                'layout_slot_id': 'kitchen_counter', 'canonical_front_axis': '+Y',
                'runtime_sha256': self.adapter.COUNTER_COMPONENT_SHA256,
                'source_geometry_variant': {'kind': 'counter_long_axis_reflection',
                                            'source_wrapper_sha256': self.adapter.COUNTER_COMPONENT_SHA256}}
        self.assertTrue(self.adapter.reflected_counter_winding_required(item))
        item['source_geometry_variant']['kind'] = 'unknown'
        with self.assertRaises(ValueError):
            self.adapter.reflected_counter_winding_required(item)
        item['canonical_transform'][0] = 1
        self.assertFalse(self.adapter.reflected_counter_winding_required(item))


if __name__ == '__main__':
    unittest.main()
