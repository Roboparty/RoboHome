import importlib.util
import ast
from pathlib import Path
import unittest
import hashlib
import json
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

PATH = Path(__file__).resolve().parents[1] / 'probe_selected_assets.py'


class SourceProbeTests(unittest.TestCase):
    def test_multiple_cached_sources_publish_full_cache_only_once(self):
        sys.path.insert(0,str(PATH.parent))
        import probe_selected_assets as probe
        import asset_import as adapter
        import source_probe_contract as contract
        from stage_checkpoint import atomic_json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            entities,records = [],{}
            transform = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
            for index in range(2):
                source = root/('source'+str(index)+'.glb')
                source.write_bytes(b'source'+str(index).encode())
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                entity = {'entity_id':str(index),'asset_id':str(index),'canonical_path':str(source),
                    'asset_sha256':digest,'runtime_sha256':digest,'canonical_transform':transform,
                    'canonical_front_axis':'+Y','uniform_scale':1,'source_dimensions_m':[1,2,3]}
                entities.append(entity)
                key = probe.source_key(entity,probe.unscaled_transform(transform,1))
                records[key] = {**entity,'key':key,'passed':True,'dimensions_m':[1,2,3],
                    'blender_version':'5.2.1 LTS','probe_implementation_sha256':'current',
                    'source_frame_contract':{'canonical_front_axis':'+Y','units':None,'up_axis':None},
                    'source_dependency_sha256':{str(source):digest},
                    'mesh_material_records':[{'materials':[{'node_graph':{'use_nodes':False}}]}]}
            manifest, out = root/'manifest.json',root/'probe.json'
            manifest.write_text(json.dumps({'entities':entities}))
            atomic_json(out,{'lookup':records,'records':list(records.values())})
            argv = ['probe','--manifest',str(manifest),'--out',str(out),'--helpers-dir',str(root)]
            with patch.dict(sys.modules,{'bpy':SimpleNamespace(app=SimpleNamespace(version_string='5.2.1 LTS'))}), \
                 patch.object(sys,'argv',argv),patch.object(contract,'_PREPARATION_CONTEXT_CONFIGURED',False), \
                 patch.object(contract,'implementation_signature',return_value='current'), \
                 patch.object(contract,'record_preparation_scope',return_value={'mode':'native_importer_graph','sha256':'scoped'}), \
                 patch.object(adapter,'load_module',return_value=SimpleNamespace()), \
                 patch.object(adapter,'validate_entities'),patch.object(adapter,'write_json',wraps=adapter.write_json) as write, \
                 patch('stage_checkpoint.atomic_json',wraps=atomic_json) as atomic_write:
                probe.main()
            full_writes = [call for call in write.call_args_list+atomic_write.call_args_list if Path(call.args[0]) == out]
            self.assertEqual(len(full_writes),1)
            published = json.loads(out.read_text())
            self.assertTrue(published['passed'])
            self.assertEqual(published['selected_source_count'],2)
            self.assertEqual(set(published['lookup']),set(records))
            self.assertEqual(published['serialization']['full_cache_write_count'],1)
            self.assertTrue(published['records_are_summaries'])
            self.assertNotIn('mesh_material_records',published['records'][0])
            self.assertIn('mesh_material_records',next(iter(published['lookup'].values())))

    def test_source_reuse_has_specific_misses_and_shared_dependency_hashing(self):
        sys.path.insert(0,str(PATH.parent))
        import run_fixed_layout_preview as preview
        import source_probe_contract as contract
        self.assertTrue(hasattr(preview,'source_measurement_decision'))
        with tempfile.TemporaryDirectory() as tmp:
            source,texture=Path(tmp)/'source.glb',Path(tmp)/'texture.png'
            source.write_bytes(b'source'); texture.write_bytes(b'texture')
            hashes={str(path):hashlib.sha256(path.read_bytes()).hexdigest() for path in (source,texture)}
            entity={'source_geometry_probe_key':'key','canonical_path':str(source),'runtime_path':str(source),
                    'asset_sha256':hashes[str(source)],'runtime_sha256':hashes[str(source)],
                    'source_dimensions_m':[1,2,3],'canonical_front_axis':'+Y','units':'m','up_axis':'Z'}
            record={**entity,'passed':True,'dimensions_m':[1,2,3],'blender_version':'5.2.1 LTS',
                    'probe_implementation_sha256':'importer','source_dependency_sha256':hashes,
                    'source_frame_contract':{key:entity[key] for key in ('canonical_front_axis','units','up_axis')}}
            data={'lookup':{'key':record}}
            original_open=Path.open; reads=[]
            def counting_open(path,*args,**kwargs):
                if str(path) in hashes:reads.append(str(path))
                return original_open(path,*args,**kwargs)
            with patch.object(contract,'_PREPARATION_CONTEXT_CONFIGURED',False),patch.object(Path,'open',counting_open):
                self.assertTrue(preview.selected_sources_measured([entity,entity],data,'importer'))
                self.assertEqual(reads.count(str(source)),1)
                self.assertEqual(reads.count(str(texture)),1)
                check=preview.source_measurement_decision
                self.assertEqual(check(entity,{},'importer')['reason'],'geometry_record_missing')
                self.assertEqual(check(entity,data,'importer',blender_version='5.3')['reason'],'blender_version_changed')
                self.assertEqual(check(dict(entity,canonical_front_axis='+X'),data,'importer')['reason'],'source_coordinate_frame_changed')
                self.assertEqual(check(dict(entity,asset_sha256='changed'),data,'importer')['reason'],'source_content_identity_changed')
                self.assertEqual(check(entity,data,'new-importer')['reason'],'import_or_material_rules_changed')
                texture.write_bytes(b'changed texture')
                self.assertEqual(check(entity,data,'importer')['reason'],'texture_or_dependency_changed')

    def test_sink_mount_probe_persists_only_when_diagnostic_previews_are_requested(self):
        tree = ast.parse(PATH.read_text())
        main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'main')
        sink_branch = next(node for node in ast.walk(main)
                           if isinstance(node, ast.If) and 'args.sink_mount_probe' in ast.unparse(node.test))
        branch = ast.unparse(sink_branch)
        self.assertIn('args.sink_mount_probe_previews or args.render_source_previews', branch)
        self.assertIn('bpy.ops.wm.save_as_mainfile', branch)
        self.assertIn('render_source_previews', branch)

    def test_portable_ast_identity_ignores_new_empty_type_parameter_field(self):
        sys.path.insert(0,str(PATH.parent))
        from source_probe_contract import canonical_ast_dump
        tree = ast.parse('def import_source(asset):\n    return asset\n')
        before = canonical_ast_dump(tree)
        function = tree.body[0]
        if 'type_params' not in function._fields:
            function._fields = (*function._fields,'type_params')
        function.type_params = []
        self.assertEqual(before,canonical_ast_dump(tree))
        function.type_params = [ast.Name(id='T',ctx=ast.Load())]
        self.assertNotEqual(before,canonical_ast_dump(tree))

    def test_mdl_change_invalidates_translated_record_but_keeps_native_graph(self):
        sys.path.insert(0,str(PATH.parent))
        from source_probe_contract import preparation_signatures, record_implementation_matches
        with tempfile.TemporaryDirectory() as tmp:
            code,helpers = Path(tmp)/'code',Path(tmp)/'helpers'
            code.mkdir()
            (helpers/'base').mkdir(parents=True)
            for name in ('source_probe_contract.py','asset_import.py','usd_material_compat.py','probe_selected_assets.py'):
                (code/name).write_text((PATH.parent/name).read_text())
            (helpers/'base/importer.py').write_text('def import_entity(): pass\n')
            before = preparation_signatures(code,helpers)
            native = {'probe_implementation_scope':{'mode':'native_importer_graph','sha256':before['native_importer_graph']}}
            translated = {'probe_implementation_scope':{'mode':'translated_mdl','sha256':before['translated_mdl']}}
            mdl = code/'usd_material_compat.py'
            mdl.write_text(mdl.read_text()+'\nNEW_MDL_TEMPLATE = 42\n')
            after = preparation_signatures(code,helpers)
            self.assertTrue(record_implementation_matches(native,'new-full',after))
            self.assertFalse(record_implementation_matches(translated,'new-full',after))
            adapter = code/'asset_import.py'
            adapter.write_text(adapter.read_text()+'\nGEOMETRY_CHANGE = 42\n')
            changed_geometry = preparation_signatures(code,helpers)
            self.assertFalse(record_implementation_matches(native,'new-full',changed_geometry))
            self.assertFalse(record_implementation_matches(translated,'new-full',changed_geometry))

    def test_legacy_record_requires_exact_implementation_until_explicit_migration(self):
        sys.path.insert(0,str(PATH.parent))
        from source_probe_contract import record_implementation_matches
        record = {'probe_implementation_sha256':'old'}
        self.assertTrue(record_implementation_matches(record,'old',{}))
        self.assertFalse(record_implementation_matches(record,'new',{}))

    def test_dependency_hash_allows_read_access_time_change(self):
        sys.path.insert(0,str(PATH.parent))
        from source_probe_contract import DependencyHashMemo
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/'source.glb'
            source.write_bytes(b'real source bytes')
            stat = source.stat()
            fields = {name:getattr(stat,name) for name in ('st_dev','st_ino','st_size','st_mtime_ns','st_ctime_ns','st_atime_ns')}
            before = SimpleNamespace(**fields)
            after = SimpleNamespace(**{**fields,'st_atime_ns':fields['st_atime_ns']+1000000})
            with patch.object(Path,'resolve',return_value=source), patch.object(Path,'stat',side_effect=[before,after]):
                self.assertEqual(DependencyHashMemo().digest(source),hashlib.sha256(b'real source bytes').hexdigest())

    def test_dependency_hash_rejects_actual_size_change_during_read(self):
        sys.path.insert(0,str(PATH.parent))
        from source_probe_contract import DependencyHashMemo
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/'source.glb'
            source.write_bytes(b'initial')
            original_open = Path.open
            class MutatingRead:
                def __init__(self,stream):
                    self.stream,self.changed = stream,False
                def __enter__(self):
                    return self
                def __exit__(self,*args):
                    self.stream.close()
                def read(self,size):
                    data = self.stream.read(size)
                    if not self.changed:
                        self.changed = True
                        with open(source,'wb') as writer:
                            writer.write(b'actually changed longer source')
                    return data
            with patch.object(Path,'open',side_effect=lambda path,*args,**kwargs:MutatingRead(original_open(path,*args,**kwargs)),autospec=True):
                with self.assertRaisesRegex(OSError,'Dependency changed during hashing'):
                    DependencyHashMemo().digest(source)

    def test_camera_edits_keep_importer_fingerprint_but_geometry_edits_invalidate(self):
        sys.path.insert(0, str(PATH.parent))
        from source_probe_contract import implementation_signature
        with tempfile.TemporaryDirectory() as tmp:
            code = Path(tmp) / 'code'
            helpers = Path(tmp) / 'helpers'
            code.mkdir()
            (helpers / 'base').mkdir(parents=True)
            for name in ('source_probe_contract.py', 'asset_import.py', 'usd_material_compat.py', 'probe_selected_assets.py'):
                (code / name).write_text((PATH.parent / name).read_text())
            (helpers / 'base/importer.py').write_text('def import_entity(): pass\n')
            first = implementation_signature(code, helpers)
            (code / 'blender_replace_render.py').write_text('camera_resolution = 123\n')
            (code / 'render_saved_scene.py').write_text('samples = 1\n')
            self.assertEqual(first, implementation_signature(code, helpers))
            probe = code / 'probe_selected_assets.py'
            probe.write_text(probe.read_text().replace('span * 1.8', 'span * 1.9'))
            self.assertEqual(first, implementation_signature(code, helpers))
            (code / 'asset_import.py').write_text((code / 'asset_import.py').read_text() + '\nGEOMETRY_TOLERANCE = .2\n')
            self.assertNotEqual(first, implementation_signature(code, helpers))

    def test_dependency_memo_reads_once_but_detects_changed_texture_and_fresh_resume(self):
        sys.path.insert(0, str(PATH.parent))
        from source_probe_contract import DependencyHashMemo, dependency_hashes_match
        with tempfile.TemporaryDirectory() as tmp:
            texture = Path(tmp) / 'texture.png'
            texture.write_bytes(b'original')
            record = {'source_dependency_sha256': {str(texture): hashlib.sha256(b'original').hexdigest()}}
            memo = DependencyHashMemo()
            original_open = Path.open
            reads = []
            def tracked_open(path, *args, **kwargs):
                reads.append(path)
                return original_open(path, *args, **kwargs)
            with patch.object(Path, 'open', tracked_open):
                self.assertTrue(dependency_hashes_match(record, memo))
                self.assertTrue(dependency_hashes_match(record, memo))
                self.assertEqual(len(reads), 1)
                self.assertTrue(dependency_hashes_match(record, DependencyHashMemo()))
                self.assertEqual(len(reads), 2)
            texture.write_bytes(b'changed!')
            stat = texture.stat()
            import os
            os.utime(texture, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
            self.assertFalse(dependency_hashes_match(record, memo))

    def test_remove_uniform_scale_without_changing_translation(self):
        spec = importlib.util.spec_from_file_location('probe', PATH)
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)
        matrix = [2,0,0,3,0,2,0,4,0,0,2,5,0,0,0,1]
        self.assertEqual(probe.unscaled_transform(matrix, 2), [1,0,0,3,0,1,0,4,0,0,1,5,0,0,0,1])
        with self.assertRaises(ValueError):
            probe.unscaled_transform(matrix, 0)

    def test_empty_imported_shader_cache_rejected(self):
        spec = importlib.util.spec_from_file_location('probe', PATH)
        probe = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(probe)
        record = {'mesh_material_records': [{'materials': [{'node_graph': {'use_nodes': True, 'nodes': [], 'links': []}}]}]}
        self.assertFalse(probe.cached_materials_valid(record))


if __name__ == '__main__':
    unittest.main()
