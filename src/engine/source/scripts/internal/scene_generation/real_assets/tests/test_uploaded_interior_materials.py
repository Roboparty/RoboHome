
from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class UploadedInteriorMaterialTests(unittest.TestCase):
    def test_directx_conversion_preserves_source_and_other_channels_and_checks_cache(self):
        from PIL import Image
        from uploaded_interior_materials import convert_directx_normal
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/'normal.png'
            image = Image.new('RGBA', (2, 1))
            image.putdata([(10, 20, 30, 40), (50, 200, 70, 80)])
            image.save(source)
            original = source.read_bytes()
            first = convert_directx_normal(source, root/'cache')
            with Image.open(first['source_path']) as converted:
                self.assertEqual(list(converted.getdata()), [(10, 235, 30, 40), (50, 55, 70, 80)])
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(first['source_sha256'], hashlib.sha256(original).hexdigest())
            self.assertFalse(first['cache_hit'])
            second = convert_directx_normal(source, root/'cache')
            self.assertTrue(second['cache_hit'])
            Path(first['source_path']).write_bytes(b'corrupt derivative')
            repaired = convert_directx_normal(source, root/'cache')
            self.assertFalse(repaired['cache_hit'])
            self.assertEqual(repaired['sha256'], first['sha256'])

    def library(self, root,include_floors=False):
        from PIL import Image
        library = root/'library'
        registry = library/'registry'
        registry.mkdir(parents=True)
        upload = library/'materials/interior_blender_20261009'
        rows = []
        sources=[
            ('Wallpaper001A', 'wall', 'small/wallpaper'),
            ('Wood049', 'wood', 'large/wood'),
            ('Wood080', 'wood', 'large/wood'),
            ('Fabric032', 'fabric', 'large/fabric'),
            ('Fabric078', 'fabric', 'large/fabric'),
        ]
        if include_floors:
            sources.extend((('WoodFloor001','floor','large/floor'),('WoodFloor002','floor','large/floor'),
                            ('Tiles001','tile','large/tile'),('Tiles002','tile','large/tile')))
        for index, (name, category, folder) in enumerate(sources):
            textures = upload/'resources'/folder/(name+'_2K-JPG')
            textures.mkdir(parents=True)
            for channel in ('Color', 'Roughness', 'NormalDX', 'Displacement'):
                Image.new('RGB', (8, 8), (index*20+10, 120, 80)).save(textures/(name+'_2K_'+channel+'.jpg'))
            rows.append({'asset_id':'material:interior_blender_20261009:'+name,
                         'name':name, 'blender_material_name':name, 'category':category,
                         'source_kind':'ambientCG textures', 'texture_count':4,
                         'collection_relative_path':'presets/'+name+'.blend',
                         'dependency_path':_fixture_path('obsolete/machine/pack.blenddata'),
                         'acceptance_status':'not_evaluated_by_library_setup'})
        # The real registered folder is Unicode; discovery must use the declared
        # resource directory rather than record absolute paths.
        resources = upload/'resources'
        resources.rename(upload/'\u8d44\u6e90\u4f9d\u8d56')
        (registry/'interior_materials_20261009.jsonl').write_text('\n'.join(json.dumps(r) for r in rows)+'\n')
        (registry/'manifest.json').write_text(json.dumps({'links':[{
            'library_path':'materials/interior_blender_20261009',
            'material_catalog':'registry/interior_materials_20261009.jsonl',
            'metadata_sha256':{},
        }]}))
        (registry/'supplemental_files.jsonl').write_text('')
        external = root/'source_upload'
        upload.rename(external)
        upload.symlink_to(external, target_is_directory=True)
        index = registry/'interior_materials_20261009.jsonl'
        index.rename(external/'material_assets.jsonl')
        index.symlink_to(external/'material_assets.jsonl')
        return library

    def test_floor_sources_selection_history_and_packaging_are_complete_and_independent(self):
        import structural_material_selection as selection
        from usage_ledger import commit,read_counts
        from structural_material_application import validate_material_manifest
        sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'physics_isaac'))
        import rhg_visual_scene_package_v16_60 as package
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            catalog,report=selection.prepare_material_catalog(self.library(root,include_floors=True),root/'cache',expanded=False)
            self.assertEqual(report['eligible_pool_sizes']['floor_dry'],2)
            self.assertEqual(report['eligible_pool_sizes']['floor_wet'],2)
            plan={'rooms':[{'room_id':rid,'room_type':kind} for rid,kind in
                           (('living','living'),('master','bedroom'),('bath','bathroom'),('kitchen','kitchen'),('balcony','balcony'))]}
            first=selection.select_structural_materials(catalog,'scene',19,{},floor_plan=plan,policy='content_diverse_v1')
            self.assertEqual(first,selection.select_structural_materials(catalog,'scene',19,{},floor_plan=plan,policy='content_diverse_v1'))
            validate_material_manifest(first)
            self.assertEqual(first['room_floor_roles'],{'living':'floor_dry','master':'floor_dry','bath':'floor_wet','kitchen':'floor_wet','balcony':'floor_wet'})
            ledger=root/'usage.json'
            commit(ledger,'first','accepted',first['usage_choices'])
            second=selection.select_structural_materials(catalog,'scene',19,read_counts(ledger),floor_plan=plan,policy='content_diverse_v1')
            for role in ('interior_wall','floor_dry','floor_wet'):
                self.assertNotEqual(first['roles'][role]['material_id'],second['roles'][role]['material_id'])
            self.assertTrue(second['roles']['door_leaf']['single_candidate_shortage'])
            override=selection.select_structural_materials(catalog,'scene',19,{},floor_plan=plan,
                policy='content_diverse_v1',wall_material_id=second['roles']['interior_wall']['material_id'])
            for role in ('door_leaf','floor_dry','floor_wet'):
                self.assertEqual(first['roles'][role],override['roles'][role])
            for role in ('floor_dry','floor_wet'):
                spec=first['roles'][role]
                self.assertEqual(set(spec['channels']),{'baseColor','roughness','normal'})
                self.assertIn('green',spec['normal_convention_provenance'])
                self.assertIn(spec['channels']['normal']['conversion']['source_path'],first['source_dependency_sha256'])
                self.assertEqual(spec['texture_scale_m'],[1,1])
            scene=root/'scene'
            scene.mkdir()
            first['assignments']=[{'object_name':'floor__'+room,'room_id':room,'role':role}
                                  for room,role in first['room_floor_roles'].items()]
            first['application']={'passed':True,'assignment_sha256':'fixture'}
            path=scene/'structural_material_manifest.json'
            path.write_text(json.dumps(first))
            composition={'structural_material_manifest':{'path':path.name,'sha256':package.file_sha256(path)}}
            (scene/'composition_manifest.runtime.json').write_text(json.dumps(composition))
            materials,record=package.package_structural_material_manifest(scene,composition)
            contract={'materials':materials,'structural_material_manifest':record}
            self.assertEqual(package.structural_contract_issues(scene,contract),[])
            self.assertEqual(record['room_floor_roles'],first['room_floor_roles'])
            for role in ('floor_dry','floor_wet'):
                self.assertEqual(set(materials[role]['required_channels']),{'baseColor','roughness','normal'})
                for channel in materials[role]['channels'].values():
                    self.assertEqual(package.file_sha256(scene/channel['package_path']),channel['sha256'])
            record['room_floor_roles']={}
            self.assertIn({'kind':'room_floor_role_contract_mismatch'},package.structural_contract_issues(scene,contract))

    def test_floor_limit_counts_decoded_distinct_sets_and_reaches_ninth_registered_source(self):
        from PIL import Image
        import structural_material_selection as selection
        for corrupt in (True,False):
            with self.subTest(corrupt=corrupt),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                library=self.library(root)
                index=library/'registry/interior_materials_20261009.jsonl'
                rows=[json.loads(line) for line in index.read_text().splitlines()]
                for i in range(9):
                    name='WoodFloor'+str(i).zfill(3)
                    folder=root/'source_upload'/'\u8d44\u6e90\u4f9d\u8d56'/'large/floor'/(name+'_2K-JPG')
                    folder.mkdir(parents=True)
                    for channel in ('Color','Roughness','NormalDX','Displacement'):
                        path=folder/(name+'_2K_'+channel+'.jpg')
                        Image.new('RGB',(8,8),(10 if i < 8 else 220,120,80)).save(path)
                        if corrupt and i < 8 and channel=='Color':path.write_bytes(b'broken color image')
                    rows.append({'asset_id':'material:'+name,'name':name,'blender_material_name':name,
                                 'category':'floor','source_kind':'ambientCG textures'})
                index.write_text('\n'.join(json.dumps(row) for row in rows)+'\n')
                _,report=selection.prepare_material_catalog(library,root/'cache',expanded=False)
                self.assertEqual(report['eligible_pool_sizes']['floor_dry'],1 if corrupt else 2)
                self.assertIn('material:WoodFloor008',report['eligible_material_ids']['floor_dry'])

    def test_registered_catalog_maps_reviewed_roles_and_tracks_original_normal(self):
        import structural_material_selection as selection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = self.library(root)
            catalog, report = selection.prepare_material_catalog(library, root/'cache')
            self.assertEqual(report['eligible_pool_sizes'], {'interior_wall':2, 'door_family':1,'floor_dry':0,'floor_wet':0})
            payload = json.loads(catalog.read_text())
            ids = [item['material_id'] for pool in payload['pools'].values() for item in pool]
            self.assertFalse(any('Fabric078' in item or 'Wood080' in item for item in ids))
            chosen = selection.select_structural_materials(catalog, 'scene', 3, {},
                wall_material_id='material:interior_blender_20261009:Wallpaper001A',
                door_family_id='material:interior_blender_20261009:Wood049')
            wall = chosen['roles']['interior_wall']
            self.assertEqual(wall['normal_convention'], 'OpenGL')
            self.assertIn('green', wall['normal_convention_provenance'])
            normal = wall['channels']['normal']
            self.assertIn(normal['conversion']['source_path'], chosen['source_dependency_sha256'])
            self.assertEqual(wall['quality_provenance'], 'source_quality_tier_and_numeric_score_unspecified')
            _, cached = selection.prepare_material_catalog(library, root/'cache')
            self.assertTrue(cached['cache_hit'])
            for path in (normal['source_path'], normal['conversion']['receipt_path']):
                Path(path).write_bytes(b'corrupt cache entry')
                _, rebuilt = selection.prepare_material_catalog(library, root/'cache')
                self.assertFalse(rebuilt['cache_hit'])
                self.assertEqual(rebuilt['eligible_pool_sizes'], report['eligible_pool_sizes'])
            from structural_material_application import validate_material_manifest
            validate_material_manifest(chosen)
            Path(normal['conversion']['source_path']).write_bytes(b'changed original')
            with self.assertRaisesRegex(ValueError, 'normal conversion source'):
                validate_material_manifest(chosen)
            again = selection.select_structural_materials(catalog, 'scene', 3, {})
            self.assertNotEqual(again['roles']['interior_wall']['material_id'], wall['material_id'])

    def test_catalog_symlink_rejects_unregistered_external_target(self):
        import structural_material_selection as selection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = self.library(root)
            index = library/'registry/interior_materials_20261009.jsonl'
            unexpected = root/'unregistered.jsonl'
            unexpected.write_bytes(index.read_bytes())
            index.unlink()
            index.symlink_to(unexpected)
            with self.assertRaisesRegex(ValueError, 'outside_registered_collection'):
                selection.prepare_material_catalog(library, root/'cache')
