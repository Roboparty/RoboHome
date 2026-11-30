import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


class StructuralSelectionTests(unittest.TestCase):
    def test_hash_read_access_time_change_is_not_source_mutation(self):
        import structural_material_selection as selection
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'texture'
            path.write_bytes(b'stable source')
            stat = path.stat()
            fields = {key:getattr(stat,key) for key in ('st_dev','st_ino','st_size','st_mtime_ns','st_ctime_ns')}
            before = SimpleNamespace(**fields,st_atime_ns=1)
            after = SimpleNamespace(**fields,st_atime_ns=2)
            with patch.object(Path,'stat',side_effect=[before,after]):
                self.assertEqual(selection.MaterialHashMemo().digest(path),hashlib.sha256(b'stable source').hexdigest())
            after.st_size += 1
            with patch.object(Path,'stat',side_effect=[before,after]):
                with self.assertRaisesRegex(OSError,'changed during hashing'):
                    selection.MaterialHashMemo().digest(path)

    def test_registered_wallcloth_sets_are_admitted_but_upholstery_is_not(self):
        import structural_material_selection as selection
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = self.library(root)
            provider = library/'materials/polyhaven_gap_fill_20261005/manifest.json'
            provider.parent.mkdir(parents=True)
            assets = {}
            for index,slug in enumerate(('rough_linen','terlenka','cotton_jersey','poly_wool_herringbone')):
                folder = provider.parent/'textures'/slug
                folder.mkdir(parents=True)
                files = []
                for channel in ('Diffuse','Rough','nor_gl'):
                    path = folder/(channel+'.jpg')
                    Image.new('RGB',(8,9),(index*50,120,80)).save(path)
                    files.append({'map':channel,'relpath':str(path.relative_to(provider.parent)),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
                assets[slug] = {'role':'accent_wallcloth_candidate' if index==0 else 'soft_fabric_candidate' if index==3 else 'bedroom_wallcloth_candidate','page_url':'https://polyhaven.com/a/'+slug,'files':files}
            provider.write_text(json.dumps({'license':'CC0','assets':assets}))
            (library/'registry/supplemental_files.jsonl').write_text(json.dumps({'library_path':str(provider)})+'\n')
            catalog,report = selection.prepare_material_catalog(library,root/'cache')
            self.assertEqual(report['eligible_pool_sizes']['interior_wall'],5)
            self.assertNotIn('polyhaven:poly_wool_herringbone',report['eligible_material_ids']['interior_wall'])
            for slug in ('terlenka','cotton_jersey'):
                self.assertIn('polyhaven:'+slug,report['eligible_material_ids']['interior_wall'])
            for slug in ('rough_linen','terlenka','cotton_jersey'):
                selected = selection.select_structural_materials(catalog,'scene',0,{},wall_material_id='polyhaven:'+slug)['roles']['interior_wall']
                self.assertEqual(selected['texture_scale_m'],[.3,.3])
                self.assertIn('engineering',selected['texture_scale_provenance'])
                self.assertEqual(selected['channels']['normal']['image_size'],[8,9])

    def test_explicit_overrides_preserve_pool_and_reject_unavailable_choice(self):
        import structural_material_selection as selection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog,_ = selection.prepare_material_catalog(self.library(root),root/'cache')
            chosen = selection.select_structural_materials(catalog,'scene',3,{},wall_material_id='polyhaven:WallB',door_family_id='ambientcg:Wood094')
            self.assertEqual(chosen['roles']['interior_wall']['material_id'],'polyhaven:WallB')
            self.assertEqual(chosen['roles']['interior_wall']['eligible_pool_size'],2)
            self.assertFalse(chosen['roles']['interior_wall']['single_candidate_shortage'])
            self.assertEqual(chosen['roles']['door_leaf']['family_id'],'ambientcg:Wood094')
            self.assertEqual(chosen['roles']['door_leaf']['selection_reason'],'explicit_configuration_override')
            with self.assertRaisesRegex(ValueError,'requested_structural_material_unavailable'):
                selection.select_structural_materials(catalog,'scene',3,{},wall_material_id='unknown')

    def library(self,root):
        from PIL import Image
        library = root/'library'
        (library/'registry').mkdir(parents=True)
        source = library/'materials/scenesmith_original'
        for name in ('WallA','WallB','Wood092','Wood094','Wood095'):
            folder = source/name
            folder.mkdir(parents=True)
            prefix = name+'_1K-JPG' if name.startswith('Wood') else name
            for channel in ('Color','NormalGL','Roughness'):
                color = {'WallA':50,'WallB':180,'Wood092':30,'Wood094':100,'Wood095':210}[name]
                Image.new('RGB',(8,8),(color,120,80)).save(folder/(prefix+'_'+channel+'.jpg'))
            if not name.startswith('Wood'):
                (folder/'asset_metadata.json').write_text(json.dumps({'source':'Poly Haven','source_license':'CC0-1.0','source_url':'https://polyhaven.com/a/'+name,'tags':['interior wall'],'texture_scale_m':[1.5,1.5]}))
        (library/'registry/manifest.json').write_text(json.dumps({'links':[{'library_path':'materials/scenesmith_original','name':'original_scenesmith_materials'}]}))
        (library/'registry/supplemental_files.jsonl').write_text('')
        return library

    def test_same_seed_varies_wall_and_door_and_matches_door_family(self):
        import structural_material_selection as selection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog,report = selection.prepare_material_catalog(self.library(root),root/'cache')
            first = selection.select_structural_materials(catalog,'scene',3,{})
            self.assertEqual(first,selection.select_structural_materials(catalog,'scene',3,{}))
            results = [selection.select_structural_materials(catalog,'scene',seed,{}) for seed in range(30)]
            for role in ('interior_wall','door_leaf'):
                self.assertGreater(len({row['roles'][role]['material_id'] for row in results}),1)
                self.assertGreater(len({row['roles'][role]['channels']['baseColor']['sha256'] for row in results}),1)
            self.assertEqual(first['roles']['door_leaf']['family_id'],first['roles']['door_frame']['family_id'])
            self.assertEqual(len(first['usage_choices']),2)
            self.assertEqual(report['eligible_pool_sizes'],{'interior_wall':2,'door_family':3,'floor_dry':0,'floor_wet':0})

    def test_missing_corrupt_textures_and_current_source_change_rejected(self):
        import structural_material_selection as selection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = self.library(root)
            (library/'materials/scenesmith_original/WallA/WallA_NormalGL.jpg').unlink()
            (library/'materials/scenesmith_original/WallB/WallB_Color.jpg').write_bytes(b'corrupt')
            catalog,report = selection.prepare_material_catalog(library,root/'cache')
            self.assertEqual(report['eligible_pool_sizes']['interior_wall'],0)
            with self.assertRaisesRegex(ValueError,'interior_wall'):
                selection.select_structural_materials(catalog,'scene',1,{})

    def test_cache_reuses_revision_and_texture_change_invalidates(self):
        import structural_material_selection as selection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = self.library(root)
            first,report = selection.prepare_material_catalog(library,root/'cache')
            second,cached = selection.prepare_material_catalog(library,root/'cache')
            self.assertEqual(first,second)
            self.assertTrue(cached['cache_hit'])
            texture = library/'materials/scenesmith_original/WallA/WallA_Color.jpg'
            texture.write_bytes(b'changed source')
            third,changed = selection.prepare_material_catalog(library,root/'cache')
            self.assertFalse(changed['cache_hit'])
            self.assertNotEqual(report['catalog_sha256'],changed['catalog_sha256'])

    def test_new_process_reuses_stat_bound_hashed_evidence_without_rereading_textures(self):
        import structural_material_selection as selection
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            library=self.library(root)
            catalog,first=selection.prepare_material_catalog(library,root/'cache')
            expected=selection.select_structural_materials(catalog,'scene',3,{})
            original_open=Path.open
            reads=[]
            def tracked(path,*args,**kwargs):
                if path.suffix == '.jpg':reads.append(str(path))
                return original_open(path,*args,**kwargs)
            with patch.object(selection,'_HASHES',selection.MaterialHashMemo()),patch.object(Path,'open',tracked):
                cached,report=selection.prepare_material_catalog(library,root/'cache')
                self.assertTrue(report['cache_hit'])
                self.assertEqual(expected,selection.select_structural_materials(cached,'scene',3,{}))
            self.assertEqual(reads,[])
            self.assertTrue(first['verified_source_hash_evidence'])
            receipt=catalog.with_suffix('.receipt.json')
            saved=json.loads(receipt.read_text())
            path=next(iter(saved['verified_source_hash_evidence']))
            saved['verified_source_hash_evidence'][path]['sha256']='0'*64
            receipt.write_text(json.dumps(saved))
            with patch.object(selection,'_HASHES',selection.MaterialHashMemo()):
                _,invalid=selection.prepare_material_catalog(library,root/'cache')
            self.assertFalse(invalid['cache_hit'])

    def test_committed_reuse_penalty_and_saved_manifest_replay(self):
        import structural_material_selection as selection
        from usage_ledger import commit,read_counts
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog,_ = selection.prepare_material_catalog(self.library(root),root/'cache')
            first = selection.select_structural_materials(catalog,'scene',3,{})
            ledger = root/'usage.json'
            commit(ledger,'accepted','digest',first['usage_choices'])
            self.assertFalse(commit(ledger,'accepted','digest',first['usage_choices']))
            counts = read_counts(ledger)
            repeated = selection.select_structural_materials(catalog,'another',3,counts)
            self.assertEqual(sum(counts.values()),2)
            self.assertEqual(json.loads(json.dumps(first)),first)
            selected_id = first['usage_choices'][0]['asset_id']
            order = repeated['roles']['interior_wall']['weighted_order']
            used = next(row for row in order if row['usage_id'] == selected_id)
            self.assertEqual(used['committed_reuse_count'],1)

    def test_identical_texture_sets_are_not_claimed_as_material_diversity(self):
        import structural_material_selection as selection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = self.library(root)
            folder = library/'materials/scenesmith_original'
            for channel in ('Color','NormalGL','Roughness'):
                (folder/'WallB'/('WallB_'+channel+'.jpg')).write_bytes((folder/'WallA'/('WallA_'+channel+'.jpg')).read_bytes())
            catalog,report = selection.prepare_material_catalog(library,root/'cache')
            self.assertEqual(report['eligible_pool_sizes']['interior_wall'],1)
            result = selection.select_structural_materials(catalog,'scene',1,{})
            self.assertTrue(result['roles']['interior_wall']['single_candidate_shortage'])

    def test_selected_catalog_rejects_current_changed_texture_revision(self):
        import structural_material_selection as selection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog,_ = selection.prepare_material_catalog(self.library(root),root/'cache')
            first = selection.select_structural_materials(catalog,'scene',1,{})
            path = Path(first['roles']['interior_wall']['channels']['baseColor']['source_path'])
            path.write_bytes(b'new invalid revision')
            second = selection.select_structural_materials(catalog,'scene',1,{})
            self.assertNotEqual(first['roles']['interior_wall']['material_id'],second['roles']['interior_wall']['material_id'])
            self.assertTrue(second['roles']['interior_wall']['single_candidate_shortage'])

    def test_invalid_catalog_receipts_rebuild_without_trusting_partial_metadata(self):
        import structural_material_selection as selection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = self.library(root)
            catalog,original = selection.prepare_material_catalog(library,root/'cache')
            receipt = catalog.with_suffix('.receipt.json')
            for payload in ('{broken', '[]', 'null', '{}', json.dumps({**original,'source_stats':[]}), json.dumps({**original,'source_stats':{}})):
                with self.subTest(payload=payload[:30]):
                    receipt.write_text(payload)
                    rebuilt,report = selection.prepare_material_catalog(library,root/'cache')
                    self.assertEqual(catalog,rebuilt)
                    self.assertFalse(report['cache_hit'])
                    self.assertEqual(report['eligible_pool_sizes'],original['eligible_pool_sizes'])
            receipt.unlink()
            _,report = selection.prepare_material_catalog(library,root/'cache')
            self.assertFalse(report['cache_hit'])
            catalog.write_text('{corrupt')
            _,report = selection.prepare_material_catalog(library,root/'cache')
            self.assertFalse(report['cache_hit'])
            self.assertEqual(json.loads(catalog.read_text())['pools']['door_family'][0]['normal_convention'],'OpenGL')
