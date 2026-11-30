import copy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE))
from diagnostics.migrate_native_probe_cache import migrate
from source_probe_contract import implementation_signature


class NativeProbeMigrationTests(unittest.TestCase):
    def fixture(self,root):
        old,new,helpers = root/'old',root/'new',root/'helpers'
        old.mkdir()
        (helpers/'base').mkdir(parents=True)
        (helpers/'base/importer.py').write_text('def import_entity(): pass\n')
        for name in ('source_probe_contract.py','asset_import.py','usd_material_compat.py','probe_selected_assets.py'):
            shutil.copy2(CODE/name,old/name)
        shutil.copytree(old,new)
        (new/'usd_material_compat.py').write_text((new/'usd_material_compat.py').read_text()+'\nNEW_MDL_VARIANT = 42\n')
        source = root/'source.glb'
        source.write_bytes(b'unchanged native geometry and material source')
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        record = {'asset_id':'real:native','passed':True,'canonical_path':str(source),'runtime_path':str(source),
                  'asset_sha256':digest,'runtime_sha256':digest,'source_dependency_sha256':{str(source):digest},
                  'source_frame_contract':{'canonical_front_axis':'+Y','units':'m','up_axis':'Z'},
                  'source_material_compatibility':{'translated_materials':[],'compatibility_script_sha256':hashlib.sha256((old/'usd_material_compat.py').read_bytes()).hexdigest()},
                  'mesh_material_records':[{'materials':[{'node_graph':{'use_nodes':True,'nodes':[{'name':'Output','type':'ShaderNodeOutputMaterial'}],'links':[['BSDF','BSDF','Output','Surface']]}}]}],
                  'probe_implementation_sha256':implementation_signature(old,helpers)}
        translated = copy.deepcopy(record)
        translated['source_material_compatibility']['translated_materials'] = [{'family':'ue4_texture_lerp'}]
        cache = root/'probe.json'
        cache.write_text(json.dumps({'lookup':{'native':record,'mdl':translated},'probe_implementation_sha256':implementation_signature(old,helpers)}))
        return cache,source,old,new,helpers

    def test_only_unchanged_native_graph_is_migrated_and_old_cache_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache,source,old,new,helpers = self.fixture(Path(tmp))
            original = cache.read_bytes()
            report = migrate(cache,old,helpers,new,helpers)
            self.assertEqual(report['migrated_count'],1)
            self.assertEqual(Path(report['backup']).read_bytes(),original)
            payload = json.loads(cache.read_text())
            self.assertEqual(payload['lookup']['native']['probe_implementation_scope']['mode'],'native_importer_graph')
            self.assertNotIn('probe_implementation_scope',payload['lookup']['mdl'])

    def test_changed_source_is_excluded_and_changed_geometry_refuses_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache,source,old,new,helpers = self.fixture(Path(tmp))
            source.write_bytes(b'changed source')
            report = migrate(cache,old,helpers,new,helpers)
            self.assertEqual(report['migrated_count'],0)
            (new/'asset_import.py').write_text((new/'asset_import.py').read_text()+'\nGEOMETRY_CHANGE = 42\n')
            before = cache.read_bytes()
            with self.assertRaisesRegex(ValueError,'producer changed'):
                migrate(cache,old,helpers,new,helpers)
            self.assertEqual(cache.read_bytes(),before)


if __name__ == '__main__':
    unittest.main()
