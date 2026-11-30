import copy
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
import native_asset_activation as activation

class PreparedCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        source = self.root/'source'; source.write_text('source')
        self.product = self.root/'product'; self.product.write_text('product')
        self.row = dict(asset_id='asset', canonical_path=str(source), runtime_path=str(source),
            asset_sha256=activation._sha(source), runtime_sha256=activation._sha(source),
            canonical_transform=[1,0,0,1], canonical_front_axis='+Y', pool_candidate_key='key')
        self.native = SimpleNamespace(signature='import', support_signature='support', version='blender',
            validate_row=lambda *args: None)
        self.engine = self.root/'engine'
        for relative in ('scripts/prepare_asset_pool.py', 'scripts/internal/scene_generation/real_assets/source_release_preparation.py'):
            path=self.engine/relative; path.parent.mkdir(parents=True,exist_ok=True); path.write_text('# producer policy')
        self.runtime = {'artifact_cache_root':str(self.root/'shared'), 'native_source_root':str(self.engine)}
        self.calls = 0
    def produce(self, output):
        self.calls += 1; output.mkdir(parents=True)
        pool = output/'prepared_assets.sqlite3'
        with sqlite3.connect(pool) as db:
            db.execute('CREATE TABLE candidates(candidate_key,asset_id,candidate_json,geometry_json,support_json)')
            db.execute('INSERT INTO candidates VALUES(?,?,?,?,?)', ('key','asset',json.dumps(self.row),
                json.dumps({'product':{'path':str(self.product),'sha256':activation._sha(self.product)}}),'{}'))
        activation._write(pool.with_suffix('.receipt.json'),dict(schema=activation.POOL_SCHEMA,
            sha256=activation._sha(pool), importer_signature=self.native.signature,
            support_signature=self.native.support_signature,blender_version=self.native.version,source_metadata_identity='metadata',
            preparation_signature=activation._preparation_signature(self.runtime)))
        return pool
    def get(self):
        import prepared_artifact_cache as cache
        return cache.get_or_prepare(self.runtime,self.row,self.native,self.produce,time.monotonic()+10)
    def test_second_independent_call_reuses_validated_product(self):
        first, a = self.get(); second,b = self.get()
        self.assertEqual(self.calls,1); self.assertEqual(first,second); self.assertEqual(b['status'],'reused')
    def test_changed_catalog_roles_rebuilds_role_dependent_evidence(self):
        import prepared_artifact_cache as cache
        self.row['catalog_roles']=['sink']
        old,_=self.get()
        self.row['catalog_roles']=['kitchen_sink']
        self.assertIsNone(cache.lookup_prepared_candidate(self.runtime,self.row,self.native))
        new,result=self.get()
        self.assertEqual(result['status'],'prepared')
        self.assertNotEqual(old,new)
        self.assertEqual(self.calls,2)
        self.assertEqual(json.loads(activation._rows(new)[0][2])['catalog_roles'],['kitchen_sink'])

    def test_changed_role_context_rejects_old_pool_import(self):
        import prepared_artifact_cache as cache
        self.row['catalog_roles']=['sink']; pool=self.produce(self.root/'prior-role')
        self.row['catalog_roles']=['kitchen_sink']
        with self.assertRaisesRegex(ValueError,'preparation_context'):
            cache.import_prepared_pool(self.runtime,self.row,self.native,pool,time.monotonic()+10)
        self.assertEqual(list((self.root/'shared').rglob('entry.json')),[])

    def test_matching_unordered_roles_reuse_and_import(self):
        import prepared_artifact_cache as cache
        self.row['catalog_roles']=['sink','kitchen_sink','sink']; pool=self.produce(self.root/'prior-roles')
        self.row['catalog_roles']=['kitchen_sink','sink']
        cache.import_prepared_pool(self.runtime,self.row,self.native,pool,time.monotonic()+10)
        _,result=self.get()
        self.assertEqual(result['status'],'reused'); self.assertEqual(self.calls,1)

    def test_role_related_probe_context_changes_rebuild_and_reject_import(self):
        import prepared_artifact_cache as cache
        for key,value in (('layout_slot_id','kitchen_sink'),):
            with self.subTest(key=key):
                self.runtime['artifact_cache_root']=str(self.root/('context-'+key))
                pool,_=self.get(); before=self.calls
                self.row[key]=value
                with self.assertRaisesRegex(ValueError,'preparation_context'):
                    cache._validate(pool,self.row,self.native,self.runtime)
                self.get(); self.assertEqual(self.calls,before+1)

    def test_context_matches_native_role_selection_and_kitchen_rim_branch(self):
        # Execute the actual worker role expression and probe branch without
        # importing their Blender/CLI entry points or substituting their logic.
        import ast
        import prepared_artifact_cache as cache
        code=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts'
        worker=ast.parse((code/'prepare_asset_pool.py').read_text())
        assignment=next(n for n in ast.walk(worker) if isinstance(n,ast.Assign)
                        and any(isinstance(t,ast.Name) and t.id=='role' for t in n.targets)
                        and isinstance(n.value,ast.IfExp))
        expression=compile(ast.Expression(assignment.value),'<native-role>','eval')
        probe=ast.parse((code/'internal/scene_generation/real_assets/probe_selected_assets.py').read_text())
        branch=next(n for n in ast.walk(probe) if isinstance(n,ast.If)
                    and ast.unparse(n.test)=="entity.get('layout_slot_id') == 'kitchen_sink'")
        # The else branch has unrelated geometry requirements; exercise the
        # native conditional and kitchen branch verbatim.
        branch=copy.deepcopy(branch); branch.orelse=[]
        program=compile(ast.fix_missing_locations(ast.Module(body=[branch],type_ignores=[])),
                        '<native-kitchen-rim>','exec')
        for roles in (['sink'],['sink','kitchen_sink'],['table','sink','table']):
            with self.subTest(roles=roles):
                row=dict(self.row,catalog_roles=roles)
                role=eval(expression,{'row':row,'meta':{'roles':roles}})
                context=cache._preparation_context(row)
                self.assertEqual(context['role'],role)
                record={'upward_planes_m':[]}
                adapter=SimpleNamespace(mesh_bounds=lambda meshes:([0,0,.1],[1,1,1]),
                                        choose_rim_plane=lambda planes,low,high:{'height_m':.6})
                exec(program,{'entity':{'layout_slot_id':context['layout_slot_id']},
                              'record':record,'adapter':adapter,'meshes':[]})
                self.assertEqual('source_support_plane_evidence' in record,role=='kitchen_sink')
                if role=='kitchen_sink': self.assertEqual(record['source_support_plane_offset_m'],.5)

    def test_mutations_rebuild(self):
        for kind in ('source','frame','importer','support','blender','product','pool','missing'):
            with self.subTest(kind=kind):
                self.runtime['artifact_cache_root'] = str(self.root/('cache-'+kind))
                pool,_ = self.get(); before=self.calls
                if kind=='source':
                    path=Path(self.row['canonical_path']); stat=path.stat(); path.write_text(path.read_text()+'!'); os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
                    self.row['asset_sha256']=activation._sha(path); self.row['runtime_sha256']=activation._sha(path)
                elif kind=='frame': self.row['canonical_transform'].append(2)
                elif kind in ('importer','support','blender'):
                    attr={'importer':'signature','support':'support_signature','blender':'version'}[kind]; setattr(self.native,attr,getattr(self.native,attr)+'!')
                elif kind=='product': self.product.write_text('modified')
                elif kind=='pool': Path(pool).write_bytes(b'broken')
                else: Path(pool).unlink()
                self.get(); self.assertEqual(self.calls,before+1)
    def test_units_change_rebuilds(self):
        import prepared_artifact_cache as cache
        self.row['units']='m'; pool,_=self.get(); self.row['units']='cm'
        with self.assertRaisesRegex(ValueError,'candidate_changed: units'):
            cache._validate(pool,self.row,self.native,self.runtime)
        self.get(); self.assertEqual(self.calls,2)

    def test_up_axis_change_rebuilds(self):
        import prepared_artifact_cache as cache
        self.row['up_axis']='Z'; pool,_=self.get(); self.row['up_axis']='Y'
        with self.assertRaisesRegex(ValueError,'candidate_changed: up_axis'):
            cache._validate(pool,self.row,self.native,self.runtime)
        self.get(); self.assertEqual(self.calls,2)

    def test_malformed_manifests_are_misses(self):
        import prepared_artifact_cache as cache
        for malformed in ([], None, {'references':[]}, {'references':{'bad':[]}}):
            self.get()
            manifest=next((self.root/'shared').rglob('entry.json'))
            value=activation._read(manifest)
            if isinstance(malformed,dict): value.update(malformed)
            else: value=malformed
            activation._write(manifest,value)
            self.assertIsNone(cache.lookup_prepared_candidate(self.runtime,self.row,self.native))
            before=self.calls; self.get(); self.assertEqual(self.calls,before+1)

    def test_actual_producer_and_policy_changes_rebuild_and_reject_old_import(self):
        import prepared_artifact_cache as cache
        for relative in ('scripts/prepare_asset_pool.py', 'scripts/internal/scene_generation/real_assets/source_release_preparation.py'):
            pool,_=self.get(); before=self.calls
            path=self.engine/relative; stat=path.stat(); path.write_text(path.read_text()+'\n# changed gate')
            os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
            with self.assertRaisesRegex(ValueError,'preparation_signature'):
                cache.import_prepared_pool(self.runtime,self.row,self.native,pool,time.monotonic()+10)
            self.get(); self.assertEqual(self.calls,before+1)

    def test_preparation_policy_data_changes_invalidate_and_reject_import(self):
        import prepared_artifact_cache as cache
        for relative in ('configs/prepared_asset_quarantine.json',
                         'scripts/internal/scene_generation/real_assets/source_orientation_overrides.json'):
            path=self.engine/relative
            for index,content in enumerate(('{"entries":[]}', '{"entries":[{"reason":"new gate"}]}', None)):
                self.runtime['artifact_cache_root']=str(self.root/(path.stem+'-'+str(index)))
                pool,_=self.get(); before=self.calls
                if content is None: path.unlink()
                else:
                    path.parent.mkdir(parents=True,exist_ok=True); path.write_text(content)
                self.assertIsNone(cache.lookup_prepared_candidate(self.runtime,self.row,self.native))
                with self.assertRaisesRegex(ValueError,'preparation_signature'):
                    cache.import_prepared_pool(self.runtime,self.row,self.native,pool,time.monotonic()+10)
                self.get(); self.assertEqual(self.calls,before+1)

    def test_competing_writers_prepare_once(self):
        errors=[]
        def run():
            try: self.get()
            except Exception as e: errors.append(e)
        threads=[threading.Thread(target=run) for _ in range(4)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(errors,[]); self.assertEqual(self.calls,1)
    def test_import_validates_without_running_producer(self):
        import prepared_artifact_cache as cache
        pool=self.produce(self.root/'prior')
        cache.import_prepared_pool(self.runtime,self.row,self.native,pool,time.monotonic()+10)
        self.get(); self.assertEqual(self.calls,1)
    def test_legacy_import_requires_matching_explicit_producer_origin(self):
        import prepared_artifact_cache as cache
        pool=self.produce(self.root/'legacy')
        receipt=activation._read(pool.with_suffix('.receipt.json')); receipt.pop('preparation_signature')
        activation._write(pool.with_suffix('.receipt.json'),receipt)
        with self.assertRaisesRegex(ValueError,'preparation_signature'):
            cache.import_prepared_pool(self.runtime,self.row,self.native,pool,time.monotonic()+10)
        imported,_=cache.import_prepared_pool(self.runtime,self.row,self.native,pool,time.monotonic()+10,
                                            prior_source_root=self.engine)
        self.assertNotEqual(imported,pool)
        self.get(); self.assertEqual(self.calls,1)
        self.assertNotIn('preparation_signature',activation._read(pool.with_suffix('.receipt.json')))
        other=self.root/'other'; import shutil; shutil.copytree(self.engine,other)
        (other/'scripts/prepare_asset_pool.py').write_text('# different producer')
        with self.assertRaisesRegex(ValueError,'preparation_signature_origin_changed'):
            cache.import_prepared_pool(self.runtime,self.row,self.native,pool,time.monotonic()+10,
                                       prior_source_root=other)

    def test_independent_activation_calls_share_products_but_seal_local_pools(self):
        from unittest.mock import patch
        base = self.produce(self.root/'base')
        with sqlite3.connect(base) as db: db.execute('DELETE FROM candidates')
        receipt=activation._read(base.with_suffix('.receipt.json'))
        receipt['sha256']=activation._sha(base); activation._write(base.with_suffix('.receipt.json'),receipt)
        self.runtime.update(prepared_asset_pool=str(base),attribute_release='release')
        self.native.eligibility=lambda *args,**kwargs: {'eligible':True}
        row=dict(self.row, activation_discovery={},source_release_record_id='record',catalog_roles=['table'])
        self.row=row
        before=self.calls
        with patch.object(activation,'_native_context',return_value=self.native), \
             patch.object(activation,'_release_records',return_value={'asset':[]}), \
             patch.object(activation,'_stage_candidate',return_value=(row,{'delivery':'release'})), \
             patch.object(activation,'_prepare_one',side_effect=lambda runtime,row,release,out,native,deadline:self.produce(out)):
            first=activation._activate_candidates(self.runtime,[row],self.root/'case1')
            second=activation._activate_candidates(self.runtime,[row],self.root/'case2')
        self.assertEqual(first['status'],'completed',first)
        self.assertEqual(second['status'],'completed',second)
        self.assertEqual(self.calls,before+1)
        self.assertEqual(second['reused_count'],1)
        self.assertNotEqual(first['supplemental_prepared_pool'],second['supplemental_prepared_pool'])
        self.assertTrue(Path(second['supplemental_prepared_pool']).is_relative_to((self.root/'case2').resolve()))

    def test_changed_source_with_stale_claim_is_rejected_even_with_same_timestamp(self):
        self.get()
        source=Path(self.row['canonical_path']); stat=source.stat()
        source.write_text('SOURCE'); os.utime(source,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        with self.assertRaisesRegex(ValueError,'source_bytes_changed'): self.get()

    def test_dependency_change_forces_rebuild_even_with_preserved_timestamp(self):
        dependency=self.root/'dependency'; dependency.write_text('first')
        original=self.produce
        def produce(output):
            pool=original(output)
            with sqlite3.connect(pool) as db:
                value=json.loads(db.execute('SELECT support_json FROM candidates').fetchone()[0])
                value['dependencies']=[{'uri':str(dependency),'sha256':activation._sha(dependency)}]
                db.execute('UPDATE candidates SET support_json=?',(json.dumps(value),))
            receipt=activation._read(pool.with_suffix('.receipt.json')); receipt['sha256']=activation._sha(pool)
            activation._write(pool.with_suffix('.receipt.json'),receipt)
            return pool
        self.produce=produce
        self.get(); stat=dependency.stat(); dependency.write_text('other')
        os.utime(dependency,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        self.get(); self.assertEqual(self.calls,2)

    def test_native_validation_failure_does_not_publish(self):
        self.native.validate_row=lambda *args: (_ for _ in ()).throw(ValueError('native reject'))
        with self.assertRaisesRegex(ValueError,'native reject'): self.get()
        self.assertEqual(list((self.root/'shared').rglob('entry.json')),[])

if __name__=='__main__': unittest.main()
