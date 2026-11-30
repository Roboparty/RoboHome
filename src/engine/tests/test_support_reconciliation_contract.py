"""Derived poses must retain the freeze and invalidate assembly on code changes."""
import ast
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT / 'source/scripts/internal/scene_generation/real_assets'
sys.path.insert(0, str(CODE))


class AssemblyPinTests(unittest.TestCase):
    def test_assembly_policy_names_bounded_derivation_without_rewriting_freeze(self):
        from metric_layout_freeze import assembly_input, numeric
        from stage_checkpoint import fingerprint, HashMemo
        with tempfile.TemporaryDirectory() as directory:
            scene = Path(directory)
            manifest = dict(scene_id='policy',floor_plan={'rooms':[]},entities=[dict(
                entity_id='sofa',role='sofa',center_xy_m=[0.,0.],base_z_m=0.,dimensions_m=[1.,1.,1.])])
            (scene/'metric_layout_spec.json').write_text(json.dumps(numeric(manifest)))
            (scene/'metric_freeze_receipt.json').write_text(json.dumps(dict(metric_layout_sha256=fingerprint(numeric(manifest)))))
            names = ('metric_layout_spec.json', 'metric_freeze_receipt.json')
            before = {name:(scene/name).read_bytes() for name in names}
            assembly_input(scene, manifest)
            policy = json.loads((scene/'assembly_numeric_source.json').read_text())
            self.assertFalse(policy['frozen_pose_rewrite_allowed'])
            self.assertEqual(policy['pose_derivation_policy']['scope'], 'finite_precision_floor_cover_support_z_only')
            self.assertEqual(policy['metric_layout_sha256'], fingerprint(json.loads(before[names[0]])))
            self.assertEqual(policy['frozen_files_sha256'], {name:HashMemo().digest(scene/name) for name in names})
            self.assertEqual(policy['pose_derivation_policy']['max_contact_gap_m'], 1e-5)
            self.assertEqual(before, {name:(scene/name).read_bytes() for name in names})

    def test_standalone_helper_byte_invalidates_producer_signature_and_stage_input(self):
        import stable_pipeline as pipeline
        from stage_checkpoint import HashMemo, fingerprint
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            for name in ('blender_replace_render.py', 'support_reconciliation.py'):
                shutil.copyfile(CODE / name, target / name)
            adapter = target / 'blender_replace_render.py'
            helper = target / 'support_reconciliation.py'
            before = pipeline.assembly_code_signature(adapter, pipeline.RENDERER)
            helper.write_bytes(helper.read_bytes() + b'\n# standalone dependency mutation\n')
            after = pipeline.assembly_code_signature(adapter, pipeline.RENDERER)
            self.assertNotEqual(before, after)
            tree = ast.parse((CODE / 'stable_pipeline.py').read_text())
            pins = [node for node in ast.walk(tree) if isinstance(node, ast.Assign)
                    and any(isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                            and t.value.id == 'assembly_inputs' and isinstance(t.slice, ast.Constant)
                            and t.slice.value == 'support_reconciliation_code' for t in node.targets)]
            self.assertEqual(len(pins), 1, 'assembly inputs must pin actual helper bytes')
            block = compile(ast.fix_missing_locations(ast.Module(body=pins, type_ignores=[])), '<assembly pin>', 'exec')
            values = dict(assembly_inputs={}, memo=HashMemo(), CODE=target)
            exec(block, values)
            first = fingerprint(values['assembly_inputs'])
            helper.write_bytes(helper.read_bytes() + b'# second mutation\n')
            exec(block, values)
            self.assertNotEqual(first, fingerprint(values['assembly_inputs']))

    def test_persistent_receipt_byte_change_invalidates_cached_assembly(self):
        from stage_checkpoint import StageStore
        tree = ast.parse((CODE/'stable_pipeline.py').read_text())
        receipts = next(n.value for n in ast.walk(tree) if isinstance(n,ast.Assign)
                        and any(isinstance(t,ast.Name) and t.id=='reconciliation_outputs' for t in n.targets))
        with tempfile.TemporaryDirectory() as directory:
            scene = Path(directory)
            paths = eval(compile(ast.Expression(receipts), '<durable receipts>', 'eval'), dict(scene=scene))
            for path in paths:
                path.write_text('{}')
            stage = StageStore(scene/'checkpoint.json', resume=True)
            stage.complete('assemble', {'original_freeze':'frozen'}, paths)
            self.assertTrue(stage.reusable('assemble', {'original_freeze':'frozen'}))
            paths[-1].write_text('{"altered":true}')
            self.assertFalse(stage.reusable('assemble', {'original_freeze':'frozen'}))


class DerivationSemanticTests(unittest.TestCase):
    """Exercise algebra after byte binding, so outer hashes cannot mask bugs."""
    def fixture(self):
        from metric_layout_freeze import numeric
        delta=2.**-26
        entities=[dict(entity_id='rug',role='rug',center_xy_m=[0.,0.],base_z_m=0.,dimensions_m=[2.,2.,.02]),
            dict(entity_id='sofa',role='sofa',center_xy_m=[0.,0.],base_z_m=.02,dimensions_m=[1.,1.,.8],
                 support_entity_id='rug',derived_support_relation={
                    'source':'actual_floor_cover_mesh_and_furniture_bottom_contacts','added_support_parent_entity_id':'rug'}),
            dict(entity_id='pillow',role='pillow',center_xy_m=[0.,0.],base_z_m=.82,dimensions_m=[.2,.2,.1],
                 parent_entity_id='sofa')]
        for row in entities:row.update(yaw_deg=0.,uniform_scale=1.)
        original=dict(scene_id='semantic',floor_plan={'rooms':[]},entities=entities)
        current=copy.deepcopy(original)
        for row in current['entities'][1:]:row['base_z_m']+=delta
        identity=[[float(i==j) for j in range(4)] for i in range(4)]
        after=copy.deepcopy(identity);after[2][3]=delta
        report=dict(corrections=[dict(entity_id='sofa',parent_entity_id='rug',moved_entity_ids=['sofa','pillow'],
            applied_world_z_translation_m=delta,repair_budget_m=4*2.**-24,
            before=dict(gaps_m=[-delta/2],sample_count=1,passed=False),
            after=dict(gaps_m=[delta/2],sample_count=1,passed=True),
            object_readbacks={e:dict(entity_id=e,before_matrix=copy.deepcopy(identity),after_matrix=copy.deepcopy(after))
                             for e in ('sofa','pillow')})])
        return numeric(original),current,report,original

    def test_positive_includes_third_alias_descendant(self):
        from metric_layout_freeze import validate_derivation_contract
        spec,current,report,original=self.fixture()
        result=validate_derivation_contract(spec,current,report,original)
        self.assertEqual(result['pillow']['base_z_m'],current['entities'][2]['base_z_m'])

    def test_semantic_forgery_rejected_for_specific_reason(self):
        from metric_layout_freeze import validate_derivation_contract
        variants={
            'budget':'derived_precision_budget','delta':'derived_matrix_delta',
            'omit_child':'derived_support_closure','extra_child':'derived_support_closure',
            'duplicate_root':'derived_duplicate_or_unknown_root','before':'derived_before_not_negative',
            'negative':'derived_after_contact_range','missing':'derived_after_contact_missing',
            'xy':'derived_strict_center_xy_m','yaw':'derived_strict_yaw_deg',
            'scale':'derived_strict_uniform_scale','dimension':'derived_strict_dimensions_m',
            'support':'derived_strict_parent_entity_id','fixed':'derived_fixed_or_articulated_child',
            'articulated':'derived_fixed_or_articulated_child','cycle':'derived_support_cycle',
            'matrix':'derived_matrix_delta','identity':'derived_before_matrix',
            'base':'derived_base_delta'}
        for variant,reason in variants.items():
            with self.subTest(variant=variant):
                spec,current,report,original=self.fixture();c=report['corrections'][0];row=current['entities'][1]
                if variant=='budget':c['applied_world_z_translation_m']=.001;c['repair_budget_m']=.001
                elif variant=='delta':c['applied_world_z_translation_m']*=2
                elif variant=='omit_child':c['moved_entity_ids']=['sofa']
                elif variant=='extra_child':c['moved_entity_ids'].append('rug')
                elif variant=='duplicate_root':report['corrections'].append(copy.deepcopy(c))
                elif variant=='before':c['before']['gaps_m']=[0.]
                elif variant=='negative':c['after']['gaps_m']=[-1e-14]
                elif variant=='missing':c['after']['gaps_m']=[None]
                elif variant=='xy':row['center_xy_m'][0]+=1e-12
                elif variant=='yaw':row['yaw_deg']=1e-12
                elif variant=='scale':row['uniform_scale']=1.000000000001
                elif variant=='dimension':row['dimensions_m'][0]+=1e-12
                elif variant=='support':current['entities'][2]['parent_entity_id']='rug'
                elif variant=='fixed':original['entities'][2]['support_mode']='wall_fixed';current['entities'][2]['support_mode']='wall_fixed'
                elif variant=='articulated':original['entities'][2]['source_articulation']={'joint':'native'};current['entities'][2]['source_articulation']={'joint':'native'}
                elif variant=='cycle':original['entities'][0]['parent_entity_id']='pillow'
                elif variant=='matrix':c['object_readbacks']['sofa']['after_matrix'][0][3]=1e-12
                elif variant=='identity':c['object_readbacks']['sofa']['before_matrix'][2][3]=1e-12
                elif variant=='base':row['base_z_m']+=1.1e-9
                with self.assertRaisesRegex(ValueError,reason):validate_derivation_contract(spec,current,report,original)


@unittest.skipUnless(os.environ.get('RHG_SUPPORT_INTEGRATION_CASES'), 'Requires actual integration copy outputs')
class ActualDerivedMetricTests(unittest.TestCase):
    def test_two_actual_derived_scenes_resume_without_refreezing(self):
        from metric_layout_freeze import freeze
        base=Path(os.environ['RHG_SUPPORT_INTEGRATION_CASES'])
        for case in ('case02','case03'):
            with self.subTest(case=case):
                scene=base/case
                manifest=json.loads((scene/'composition_manifest.runtime.json').read_text())
                names=('metric_layout_spec.json','metric_freeze_receipt.json')
                before={name:(scene/name).read_bytes() for name in names}
                freeze(scene,manifest,scene/'original_scene_request.json',blender=os.environ['RHG_TEST_BLENDER'])
                self.assertEqual(before,{name:(scene/name).read_bytes() for name in names})

    def test_two_actual_derived_scenes_pass_original_metric_gate(self):
        from metric_layout_freeze import verify_frozen
        base = Path(os.environ['RHG_SUPPORT_INTEGRATION_CASES'])
        for case in ('case02', 'case03'):
            with self.subTest(case=case):
                scene = base / case
                original = {name:(scene/name).read_bytes() for name in
                            ('metric_layout_spec.json', 'metric_freeze_receipt.json')}
                result = verify_frozen(scene, blender=os.environ['RHG_TEST_BLENDER'])
                self.assertTrue(result['passed'], result)
                for name, data in original.items():
                    self.assertEqual((scene/name).read_bytes(), data)

    def test_forged_replayed_or_unbounded_derivations_are_rejected(self):
        from metric_layout_freeze import verify_frozen
        source = Path(os.environ['RHG_SUPPORT_INTEGRATION_CASES']) / 'case02'
        variants = ['missing_receipt', 'metric_sha', 'scene_sha', 'large_budget', 'negative_gap',
                    'missing_gap', 'duplicate_root', 'extra_entity', 'omit_child', 'delta',
                    'xy', 'yaw', 'scale', 'dimension', 'support_target', 'source_identity']
        for variant in variants:
            with self.subTest(variant=variant), tempfile.TemporaryDirectory(dir=source.parent) as directory:
                scene = Path(directory)
                for path in source.iterdir():
                    if path.is_file():
                        # Mutations are JSON-only; link the large immutable blend.
                        if path.suffix == '.blend':
                            os.link(path, scene/path.name)
                        else:
                            shutil.copyfile(path, scene/path.name)
                manifest = json.loads((scene/'composition_manifest.runtime.json').read_text())
                receipt = json.loads((scene/'support_reconciliation.json').read_text())
                seal = json.loads((scene/'support_reconciliation_seal.json').read_text())
                row = next(e for e in manifest['entities'] if e['entity_id'] == receipt['corrections'][0]['entity_id'])
                correction = receipt['corrections'][0]
                if variant == 'missing_receipt':
                    (scene/'support_reconciliation.json').unlink()
                elif variant == 'metric_sha': seal['metric_layout_sha256'] = '0'*64
                elif variant == 'scene_sha': seal['scene_sha256'] = '0'*64
                elif variant == 'large_budget':
                    correction['repair_budget_m'] = .001
                    correction['applied_world_z_translation_m'] = .0001
                elif variant == 'negative_gap': correction['after']['gaps_m'][0] = -1e-12
                elif variant == 'missing_gap': correction['after']['gaps_m'][0] = None
                elif variant == 'duplicate_root': receipt['corrections'].append(copy.deepcopy(correction))
                elif variant == 'extra_entity': correction['moved_entity_ids'].append('unrelated')
                elif variant == 'omit_child': correction['moved_entity_ids'] = []
                elif variant == 'delta': correction['applied_world_z_translation_m'] *= 2
                elif variant == 'xy': row['center_xy_m'][0] += 1e-6
                elif variant == 'yaw': row['yaw_deg'] += 1e-6
                elif variant == 'scale': row['uniform_scale'] += 1e-6
                elif variant == 'dimension': row['dimensions_m'][0] += 1e-6
                elif variant == 'support_target': row['selected_support_surface']['parent_entity_id'] = 'wrong'
                elif variant == 'source_identity': row['asset_sha256'] = '0'*64
                if variant in ('xy','yaw','scale','dimension','support_target','source_identity'):
                    (scene/'composition_manifest.runtime.json').write_text(json.dumps(manifest))
                if variant not in ('missing_receipt','metric_sha','scene_sha','xy','yaw','scale','dimension','support_target','source_identity'):
                    (scene/'support_reconciliation.json').write_text(json.dumps(receipt))
                if variant in ('metric_sha','scene_sha'):
                    (scene/'support_reconciliation_seal.json').write_text(json.dumps(seal))
                result = verify_frozen(scene, blender=os.environ['RHG_TEST_BLENDER'])
                self.assertFalse(result['passed'], result)
                reason={'metric_sha':'derived_frozen_hash','scene_sha':'derived_scene_hash',
                        'missing_receipt':'support_reconciliation.json'}.get(variant,'derived_artifact_hash')
                self.assertTrue(any(reason in error for error in result['failures']),result)


if __name__ == '__main__':
    unittest.main(verbosity=2)
