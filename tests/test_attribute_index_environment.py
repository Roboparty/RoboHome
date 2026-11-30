"""Actual configuration/environment routing and a lightweight native Python child."""
import copy,hashlib,json,os,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=(Path(__file__).resolve().parents[1] / 'src')
RA=ROOT/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0]=[str(RA),str(ROOT/'engine'),str(ROOT)]
import runtime_configuration as rc
import stable_pipeline
from real_test import run_three_houses as runner
import prepare_task_runtime as prep

class AttributeIndexEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='loading_env_test_')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.case=self.root/'case';self.case.mkdir()
        self.source=self.root/'records.jsonl'
        self.source.write_text(json.dumps({'schema_version':'1.0.0','scope_sha256':'s','record_id':'r','asset_id':'a','attributes':{'x':1}})+'\n')
        receipt={'scope_sha256':'s','release':'test','artifacts':{'records.jsonl':{'uri':str(self.source),'sha256':hashlib.sha256(self.source.read_bytes()).hexdigest()}}}
        (self.root/'delivery.json').write_text(json.dumps(receipt))
        self.cache=self.root/'index'
        self.config=copy.deepcopy(rc.DEFAULTS)
        self.config.update(asset_bundle=None,generation_mode='legacy',native_articulation_policy='disabled',
            door_physics_policy='disabled',render_device='CPU',gpu='',threads=1,seed=1,
            blender=str(self.root/'blender'),annotation_index=str(self.root/'annotation.sqlite3'),library_root=str(self.root/'library'),cache_root=str(self.root/'cache'),out_root=str(self.root/'out'),
            jobs_root=str(self.root/'jobs'),rplan_seeds=str(self.root/'rplan.json'),annotation_snapshot=str(self.root/'annotations.json'),
            cuda_kernel_cache_root=str(self.root/'cuda-kernels'),
            source_candidates=str(self.root/'candidates.json'),attribute_release=str(self.source),mdl_search_paths=[])
    def write_case(self,config):
        (self.case/'runtime.json').write_text(json.dumps(config))
        (self.case/'runtime-prep.json').write_text('{}')
    def actual_native_child(self,config,ambient=None):
        self.write_case(config)
        with patch.dict(os.environ,ambient or {},clear=False):
            if ambient is None:os.environ.pop('RHG_ATTRIBUTE_INDEX_CACHE',None)
            # These are the real production filtering and child rebuilding functions.
            isolated=runner.case_environment(self.case,native=True)
            with runner.environment_scope(isolated):
                parsed=rc.load_configuration(self.case/'runtime.json',ROOT/'engine/source')
                childenv=stable_pipeline.child_environment(parsed,self.root/'child-output')
            payload="""import sys,json,os
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from style_attribute_consumer import AttributeRelease
r=AttributeRelease(Path(sys.argv[2]))
print(json.dumps({'env':os.environ.get('RHG_ATTRIBUTE_INDEX_CACHE'),'stats':getattr(r.rows,'stats',None),'value':r.rows['r']['attributes'],'surface_precheck':json.loads(sys.argv[3])}))
"""
            completed=subprocess.run([sys.executable,'-B','-c',payload,str(RA),str(self.source),json.dumps(parsed.get('layout_surface_role_precheck'))],
                env=childenv,text=True,capture_output=True,timeout=30)
            self.assertEqual(completed.returncode,0,completed.stderr)
            result=json.loads(completed.stdout)
            return result,isolated,parsed,childenv
    def prepare(self,template_config,ambient=None):
        engine=self.root/'fixture_engine';case=engine/'runs/case';rootfs=self.root/'rootfs';rootfs.mkdir(exist_ok=True)
        template=self.root/'template.json';template.write_text(json.dumps(template_config))
        pool=self.root/'pool.sqlite3';pool.write_bytes(b'authenticated pool')
        pool.with_suffix('.receipt.json').write_text(json.dumps({'schema':'rhg.prepared_asset_pool.v2','sha256':hashlib.sha256(pool.read_bytes()).hexdigest()}))
        collision=self.root/'collision.json';collision.write_text('{}')
        with patch.dict(os.environ,ambient or {},clear=False),patch.object(prep,'_native',return_value=rc),patch.object(prep,'_qualification_preflight',return_value={'passed':True}):
            if ambient is None:os.environ.pop('RHG_ATTRIBUTE_INDEX_CACHE',None)
            runtime=prep.prepare_runtime(engine,case,rootfs,runtime_template=template,prepared_asset_pool=pool,collision_frame_mappings=collision)
            seen=os.environ.get('RHG_ATTRIBUTE_INDEX_CACHE')
        return runtime,json.loads((case/'runtime.json').read_text()),json.loads((case/'runtime-prep.json').read_text()),seen
    def test_default_off_reaches_real_native_child(self):
        result,isolated,parsed,child=self.actual_native_child(self.config)
        self.assertIsNone(result['env']);self.assertIsNone(result['stats'])
        self.assertNotIn('RHG_ATTRIBUTE_INDEX_CACHE',isolated)
        self.assertTrue(parsed['layout_surface_role_precheck'])
    def test_runtime_path_survives_both_environment_filters_and_child_hits(self):
        config=dict(self.config,attribute_index_cache_root=str(self.cache))
        cold,isolated,parsed,child=self.actual_native_child(config,{'RHG_ATTRIBUTE_INDEX_CACHE':'/wrong/inherited','RHG_UNRELATED':'discard'})
        warm,_,_,_=self.actual_native_child(config)
        self.assertEqual(cold['env'],str(self.cache));self.assertEqual(child['RHG_ATTRIBUTE_INDEX_CACHE'],str(self.cache))
        self.assertEqual(isolated['RHG_ATTRIBUTE_INDEX_CACHE'],str(self.cache));self.assertNotIn('RHG_UNRELATED',isolated)
        self.assertFalse(cold['stats']['index_cache_hit']);self.assertTrue(warm['stats']['index_cache_hit'])
        self.assertEqual(cold['value'],warm['value'])
    def test_export_entry_reaches_native_child_when_runtime_field_absent(self):
        config=dict(self.config);config.pop('attribute_index_cache_root')
        result,_,parsed,_=self.actual_native_child(config,{'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)})
        self.assertEqual(result['env'],str(self.cache))
        self.assertEqual(parsed['attribute_index_cache_root'],str(self.cache))
    def test_explicit_null_disables_inherited_export(self):
        result,_,_,_=self.actual_native_child(self.config,{'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)})
        self.assertIsNone(result['env']);self.assertIsNone(result['stats'])
    def test_prepare_export_is_persisted_for_future_clean_shell(self):
        config=dict(self.config);config.pop('attribute_index_cache_root')
        runtime,saved,receipt,seen=self.prepare(config,{'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)})
        self.assertEqual(runtime['attribute_index_cache_root'],str(self.cache));self.assertEqual(saved['attribute_index_cache_root'],str(self.cache))
        self.assertEqual(receipt['environment']['RHG_ATTRIBUTE_INDEX_CACHE'],str(self.cache));self.assertEqual(seen,str(self.cache))
        self.assertNotIn('attribute_index_cache_root',receipt['removed_non_native_keys'])
        self.assertNotIn({'key':'attribute_index_cache_root','path':str(self.cache)},receipt['missing_inputs'])
        result,_,_,_=self.actual_native_child(saved)
        self.assertEqual(result['env'],str(self.cache))
    def test_prepare_null_keeps_default_off(self):
        _,saved,receipt,seen=self.prepare(self.config,{'RHG_ATTRIBUTE_INDEX_CACHE':str(self.cache)})
        self.assertIsNone(seen);self.assertIsNone(saved['attribute_index_cache_root'])
        self.assertNotIn('RHG_ATTRIBUTE_INDEX_CACHE',receipt['environment'])
    def test_precheck_false_saved_and_delivered_to_native_config(self):
        config=dict(self.config,layout_surface_role_precheck=False)
        runtime,saved,receipt,_=self.prepare(config)
        self.assertIs(runtime['layout_surface_role_precheck'],False)
        self.assertIs(saved['layout_surface_role_precheck'],False)
        self.assertNotIn('layout_surface_role_precheck',receipt['removed_non_native_keys'])
        result,_,parsed,_=self.actual_native_child(saved)
        self.assertIs(parsed['layout_surface_role_precheck'],False);self.assertIs(result['surface_precheck'],False)
    def test_native_rejects_non_boolean_precheck(self):
        for value in ['false',0,1,None]:
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'must be boolean'):
                rc.validate_configuration(dict(self.config,layout_surface_role_precheck=value),ROOT/'engine/source')
    def test_prepare_rejects_non_boolean_precheck(self):
        for value in ['false',0,1,None]:
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'must be boolean'):
                self.prepare(dict(self.config,layout_surface_role_precheck=value))
    def test_cache_path_type_is_validated_before_native_child(self):
        for value in ['',False,42]:
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'nonempty path'):
                rc.validate_configuration(dict(self.config,attribute_index_cache_root=value),ROOT/'engine/source')
if __name__=='__main__':
    unittest.main()
