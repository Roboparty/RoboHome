"""Native successful-room snapshots and optional authenticated same-case warmth."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

ROOT=(Path(__file__).resolve().parents[1] / 'src')
sys.path.insert(0,str(ROOT/'engine/source/scripts/internal/scene_generation/real_assets'))
from joint_layout import record_completed_room_assignments
spec=importlib.util.spec_from_file_location('repair_server_house',ROOT/'engine/real_test/run_server_house.py')
server=importlib.util.module_from_spec(spec);spec.loader.exec_module(server)


class CompletedRoomAssignmentsTests(unittest.TestCase):
    def fixture(self):
        c=dict(asset_id='asset',pool_candidate_key='variant',asset_sha256='source-sha',runtime_sha256='runtime-sha',
               canonical_transform=list(range(16)),canonical_front_axis='-X',dimensions_m=[.7,1.,.9],source_dimensions_m=[.7,1.,.9],
               canonical_path='/source.glb',runtime_path='/runtime.glb',source_geometry_probe_key='probe')
        pose=dict(entity_id='item',room_id='ok_room',center_xy_m=[1.,2.],base_z_m=.9,yaw_deg=90.,dimensions_m=[.7,1.,.9],
                  source_support_geometry=dict(actual='geometry'),wall_anchor='W')
        return c,pose,{'item':(c,pose,dict(actual='evidence'))}

    def test_only_complete_successful_room_gets_exact_pose_and_candidate_identity(self):
        c,pose,chosen=self.fixture();report={}
        record_completed_room_assignments(report,'ok_room',[{'entity_id':'item'}],chosen,True)
        row=report['completed_room_assignments']['ok_room']['item']
        self.assertEqual(row['pose'],pose)
        for key in ['pool_candidate_key','asset_sha256','runtime_sha256','canonical_transform','canonical_front_axis','dimensions_m','source_dimensions_m']:
            self.assertEqual(row[key],c[key])
        self.assertEqual(row['record_id'],'variant')
        pose['center_xy_m'][0]=99.;c['dimensions_m'][0]=99.
        self.assertEqual(row['pose']['center_xy_m'],[1.,2.])
        self.assertEqual(row['dimensions_m'],[.7,1.,.9])
        json.dumps(report)

    def test_failed_room_partial_choices_never_enter_report(self):
        _,_,chosen=self.fixture();report={}
        record_completed_room_assignments(report,'failed_room',[{'entity_id':'item'}],chosen,False)
        self.assertFalse(report.get('completed_room_assignments'))

    def test_incomplete_room_cannot_be_marked_complete(self):
        _,_,chosen=self.fixture();report={}
        with self.assertRaises(ValueError):
            record_completed_room_assignments(report,'ok_room',[{'entity_id':'item'},{'entity_id':'missing'}],chosen,True)
        self.assertFalse(report.get('completed_room_assignments'))


class SameCaseMaterialCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()
        self.source=self.root/'source';impl=self.source/'scripts/internal/scene_generation/real_assets/structural_material_selection.py'
        impl.parent.mkdir(parents=True);impl.write_text('exact implementation')
        self.case=self.root/'case';self.warm=self.case/'attempt_00/cache/structural_materials';self.warm.mkdir(parents=True)
        self.dest=self.case/'attempt_01/cache';self.base=self.root/'inputs/material_cache';self.base.mkdir(parents=True)
        self.runtime=dict(cache_root=str(self.dest),generation_case_root=str(self.case),same_case_material_cache=str(self.warm))
        self.receipt=self.warm/'structural_material_catalog_test.receipt.json';catalog=self.warm/'catalog.json';catalog.write_text('catalog bytes')
        self.catalog=catalog
        self.receipt.write_text(json.dumps(dict(identity=dict(implementation_sha256=server.digest(impl)),catalog_path=str(catalog),catalog_sha256=server.digest(catalog))))

    def test_warm_seed_copies_only_same_case_cache_and_retains_native_hash_checks(self):
        report=server.seed_runtime_material_cache(self.source,self.runtime,self.base)
        self.assertTrue((self.dest/'structural_materials/catalog.json').is_file())
        self.assertEqual(server.load(self.dest/'structural_materials'/self.receipt.name)['catalog_path'],str(self.dest/'structural_materials/catalog.json'))
        self.assertTrue(report['native_cache_validation_retained'])
        self.assertEqual(report['same_case_material_cache'],str(self.warm))

    def test_cross_case_warm_path_is_rejected_before_copy(self):
        other=self.root/'other_case';other.mkdir();self.runtime['same_case_material_cache']=str(other)
        with self.assertRaises(ValueError):server.seed_runtime_material_cache(self.source,self.runtime,self.base)
        self.assertFalse(self.dest.exists())

    def test_symlink_escape_is_rejected(self):
        other=self.root/'outside';other.mkdir();link=self.case/'outside_link';link.symlink_to(other,target_is_directory=True)
        self.runtime['same_case_material_cache']=str(link)
        with self.assertRaises(ValueError):server.seed_runtime_material_cache(self.source,self.runtime,self.base)

    def test_cross_case_catalog_reference_is_rejected(self):
        other=self.root/'external.json';other.write_text('catalog bytes');v=server.load(self.receipt);v['catalog_path']=str(other);self.receipt.write_text(json.dumps(v))
        with self.assertRaises(ValueError):server.seed_runtime_material_cache(self.source,self.runtime,self.base)

    def test_changed_warm_catalog_fails_existing_native_integrity_check(self):
        self.catalog.write_text('mutated')
        with self.assertRaisesRegex(ValueError,'Historical material cache bytes changed'):
            server.seed_runtime_material_cache(self.source,self.runtime,self.base)

    def test_optional_absent_warm_path_keeps_original_seed_behavior(self):
        self.runtime.pop('same_case_material_cache');self.runtime.pop('generation_case_root')
        report=server.seed_runtime_material_cache(self.source,self.runtime,self.base)
        self.assertEqual(report['seeded'],[])
        self.assertTrue(report['native_cache_validation_retained'])


    def native_boundary(self):
        runtime_path=self.case/'attempt_01/runtime.json'
        runtime_path.parent.mkdir(parents=True,exist_ok=True)
        runtime_path.write_text(json.dumps(self.runtime))
        request=self.case/'attempt_01/request.json';request.write_text('{}')
        output=self.case/'attempt_01/generated'
        args=SimpleNamespace(source=self.source,runtime=runtime_path,request=request,output=output)
        command=Mock(return_value=dict(exit_code=1,timed_out=False,cleanup_passed=True))
        process=SimpleNamespace(execute_command=command)
        with patch.object(server,'ROOT',self.root), patch.object(server,'runtime_environment',return_value={}), patch.dict(sys.modules,process_control=process):
            self.assertEqual(server.native(args),1)
        argv=command.call_args.args[0]
        effective=Path(argv[argv.index('--config')+1])
        return runtime_path,effective,output

    def test_native_command_consumes_sanitized_runtime_after_original_cache_seed(self):
        self.runtime.update(stage_timeout_s=21,material_seed=123,render_device='CPU',
                            native_articulation_policy='disabled',door_physics_policy='disabled')
        original=json.dumps(self.runtime).encode()
        runtime_path,effective,output=self.native_boundary()
        self.assertEqual(runtime_path.read_bytes(),original)
        self.assertEqual(effective,output.parent/'native_runtime.json')
        self.assertEqual(server.load(effective),{key:value for key,value in self.runtime.items()
                         if key not in {'generation_case_root','same_case_material_cache'}})
        self.assertTrue((self.dest/'structural_materials/catalog.json').is_file())
        seed=server.load(output.parent/'material_cache_seed.json')
        self.assertEqual(seed['same_case_material_cache'],str(self.warm))
        provenance=server.load(output.parent/'runtime_adapter_provenance.json')
        self.assertEqual(provenance['input_runtime_path'],str(runtime_path))
        self.assertEqual(provenance['input_runtime_sha256'],server.digest(runtime_path))
        self.assertEqual(provenance['native_runtime_path'],str(effective))
        self.assertEqual(provenance['native_runtime_sha256'],server.digest(effective))
        self.assertEqual(provenance['removed_adapter_keys'],['generation_case_root','same_case_material_cache'])

        self.assertEqual(provenance['adapter_sha256'],server.digest(server.__file__))
        self.assertEqual(server.load(output.parent/'native_scope.json')['runtime_adapter_provenance'],provenance)
        from runtime_configuration import load_configuration
        with self.assertRaisesRegex(ValueError,'Unknown runtime configuration keys'):
            load_configuration(runtime_path,self.source)
        loaded=load_configuration(effective,self.source)
        self.assertEqual(loaded['material_seed'],123)
        self.assertEqual(loaded['stage_timeout_s'],21)
        self.assertEqual(loaded['render_device'],'CPU')

    def test_controller_recovery_budget_is_removed_but_native_door_policy_is_preserved(self):
        self.runtime.update(layout_recovery_budget=dict(max_attempts=12,max_elapsed_s=3600),
                            door_leaf_fallback_policy='open_internal_v1',
                            door_physics_policy='disabled',native_articulation_policy='disabled')
        original_runtime=copy.deepcopy(self.runtime)
        path=self.root/'controller_budget_runtime.json';server.save(path,self.runtime)
        original_bytes=path.read_bytes();original_sha=server.digest(path)
        output=self.root/'native_budget_input';output.mkdir()
        native,proof=server.prepare_native_runtime(path,self.runtime,output,original_sha)
        actual=server.load(native)
        self.assertNotIn('layout_recovery_budget',actual)
        self.assertEqual(actual['door_leaf_fallback_policy'],'open_internal_v1')
        self.assertEqual(actual,{k:v for k,v in self.runtime.items()
                         if k not in {'generation_case_root','same_case_material_cache','layout_recovery_budget'}})
        self.assertEqual(self.runtime,original_runtime)
        self.assertEqual(path.read_bytes(),original_bytes)
        self.assertEqual(proof['input_runtime_sha256'],original_sha)
        self.assertIn('layout_recovery_budget',proof['removed_adapter_keys'])
        self.assertEqual(proof['native_runtime_sha256'],server.digest(native))
        from runtime_configuration import load_configuration
        with self.assertRaisesRegex(ValueError,'Unknown runtime configuration keys: .*layout_recovery_budget'):
            load_configuration(path,self.source)
        loaded=load_configuration(native,self.source)
        self.assertEqual(loaded['door_leaf_fallback_policy'],'open_internal_v1')
        self.assertNotIn('layout_recovery_budget',loaded)

    def test_explicit_controller_source_root_is_not_a_native_generation_option(self):
        self.runtime['native_source_root']='/readonly/new_engine/source'
        path=self.root/'controller_runtime.json'
        server.save(path,self.runtime)
        original=path.read_bytes()
        output=self.root/'native_input';output.mkdir()
        native,proof=server.prepare_native_runtime(path,self.runtime,output,server.digest(path))
        self.assertNotIn('native_source_root',server.load(native))
        self.assertIn('native_source_root',proof['removed_adapter_keys'])
        self.assertEqual(path.read_bytes(),original)

    def test_explicit_source_root_must_match_executed_native_source(self):
        self.runtime['native_source_root']=str(self.root/'other_source')
        with self.assertRaisesRegex(ValueError,'source root differs'):
            self.native_boundary()
        self.runtime['native_source_root']=str(self.source)
        _,effective,_=self.native_boundary()
        self.assertNotIn('native_source_root',server.load(effective))

    def test_native_command_retains_original_runtime_path_without_adapter_keys(self):
        self.runtime.pop('generation_case_root');self.runtime.pop('same_case_material_cache')
        runtime_path,effective,output=self.native_boundary()
        self.assertEqual(effective,runtime_path)
        self.assertFalse((output.parent/'native_runtime.json').exists())
        provenance=server.load(output.parent/'runtime_adapter_provenance.json')
        self.assertEqual(provenance['removed_adapter_keys'],[])
        self.assertEqual(provenance['input_runtime_sha256'],provenance['native_runtime_sha256'])

    def test_only_two_adapter_keys_removed_other_unknown_native_keys_still_fail(self):
        self.runtime['unsupported_user_native_option']='retain-and-reject'
        _,effective,_=self.native_boundary()
        self.assertEqual(server.load(effective)['unsupported_user_native_option'],'retain-and-reject')
        from runtime_configuration import load_configuration
        with self.assertRaisesRegex(ValueError,'unsupported_user_native_option'):
            load_configuration(effective,self.source)


if __name__=='__main__':unittest.main()
