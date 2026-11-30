"""Real PBR dwelling suites from the unified catalog, with independent seeded reuse."""
from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import random
import time

from asset_selection import asset_quality_score_v16_101, selection_weight
from stage_checkpoint import atomic_json, fingerprint

SCHEMA = 'rhg.structural_material_manifest.v1'
CHANNELS = ('baseColor','roughness','normal')


class MaterialHashMemo:
    def __init__(self):
        self.records = {}

    def digest(self,path):
        path = Path(path)
        stat = path.stat()
        identity = (str(path.absolute()),stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)
        if identity not in self.records:
            digest = hashlib.sha256()
            with path.open('rb') as handle:
                for block in iter(lambda:handle.read(1024*1024),b''):
                    digest.update(block)
            after = path.stat()
            if (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns) != identity[1:]:
                raise OSError('material dependency changed during hashing')
            self.records[identity] = digest.hexdigest()
        return self.records[identity]

    def evidence(self,path):
        stat=_stat(path)
        identity=(str(Path(path).absolute()),*(stat or []))
        digest=self.records.get(identity)
        return {'sha256':digest,'hashed_stat':stat} if digest else None

    def seed_verified(self,path,record):
        if _stat(path) != record['hashed_stat']:
            raise OSError('material verified stat changed before reuse')
        self.records[(str(Path(path).absolute()),*record['hashed_stat'])]=record['sha256']


_HASHES = MaterialHashMemo()

# Provider identities reviewed against official asset pages on 2026-10-09.
# Unspecified physical sizes remain explicitly declared generation mappings.
AMBIENT_WOOD = {
    'Wood092': {'scale':[.8,.8],'scale_scope':'provider_approximate_80cm_square','technique':'Surface Photogrammetry'},
    'Wood094': {'scale':[.8,.8],'scale_scope':'engineering_door_finish_mapping_not_provider_measurement','technique':'Approximation'},
    'Wood095': {'scale':[.8,.8],'scale_scope':'engineering_door_finish_mapping_not_provider_measurement','technique':'Approximation'},
}


def _stat(path):
    try:
        stat = Path(path).stat()
        return [stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns]
    except OSError:
        return None


def _texture(path,expected=None):
    from PIL import Image
    path = Path(path)
    digest = _HASHES.digest(path)
    if expected and digest != expected:
        raise ValueError('provider_texture_hash_mismatch: '+str(path))
    with Image.open(path) as image:
        image.load()
        size = list(image.size)
        if min(size) < 1:
            raise ValueError('empty_texture: '+str(path))
    return {'source_path':str(path),'sha256':digest,'image_size':size}


def _scale(value,default,provenance):
    scale = value if isinstance(value,list) and len(value) == 2 else default
    if any(not isinstance(v,(float,int)) or not math.isfinite(v) or v <= 0 for v in scale):
        raise ValueError('invalid_texture_scale')
    return list(scale),'source_metadata_physical_scale_m' if isinstance(value,list) and len(value) == 2 else provenance


def _item(material_id,role,source,license_value,source_url,paths,*,expected=None,scale=None,scale_provenance=None,quality=None,provenance=None,normal_conversion=None):
    if not source or not license_value or not source_url or not all(name in paths for name in CHANNELS):
        raise ValueError('source_license_or_required_channels_missing')
    if not any(token in str(license_value).lower() for token in ('cc0','public domain')):
        raise ValueError('source_license_not_cleared')
    channels = {}
    for name in CHANNELS:
        channels[name] = _texture(paths[name],(expected or {}).get(name))
        channels[name]['color_space'] = 'sRGB' if name == 'baseColor' else 'raw'
    original_paths = {name:value['source_path'] for name,value in channels.items()}
    if normal_conversion:
        if (_HASHES.digest(normal_conversion['source_path']) != normal_conversion['source_sha256']
                or channels['normal']['sha256'] != normal_conversion['sha256']):
            raise ValueError('normal_conversion_dependency_mismatch')
        original_paths['normal'] = normal_conversion['source_path']
        channels['normal']['conversion'] = normal_conversion
    if len({str(Path(path).parent) for path in original_paths.values()}) != 1:
        raise ValueError('channels_are_not_one_material_set')
    item = {'asset_id':material_id,'material_id':material_id,'family_id':material_id,'role':role,'source':source,
            'license':license_value,'source_url':source_url,'channels':channels,'required_channels':list(CHANNELS),
            'normal_convention':'OpenGL','normal_convention_provenance':'explicit_NormalGL_or_nor_gl_source_channel',
            'texture_scale_m':scale,'texture_scale_provenance':scale_provenance,'uv_policy':'world_box_metres',
            'roughness_default':.65 if role == 'interior_wall' else .45,'quality_tier':None,
            'quality_provenance':'source_quality_tier_and_numeric_score_unspecified','source_provenance':provenance or {}}
    if normal_conversion:
        item['normal_convention_provenance'] = 'DirectX_source_converted_by_inverting_encoded_green_channel_lossless_PNG'
    for name in ('quality_tier','quality_score','quality_overall'):
        if quality and quality.get(name) is not None:
            item[name] = quality[name]
            item['quality_provenance'] = 'source_metadata_supplied_not_new_measurement'
    item['material_revision'] = fingerprint(item)
    return item


def _descriptors(root,records,watch,cache=None,expanded=True):
    descriptors = []
    if expanded:
        from interior_material_evidence import load_evidence, admitted_role
        provider_evidence = load_evidence()
    provider = root/'materials/polyhaven_gap_fill_20261005/manifest.json'
    watch.add(str(provider))
    if provider.is_file() and any(os.path.normpath(str(row.get('library_path',''))) == str(provider) for row in records):
        manifest = json.loads(provider.read_text())
        for slug,asset in manifest.get('assets',{}).items():
            wallcloth = (slug == 'rough_linen' and asset.get('role') == 'accent_wallcloth_candidate') or (expanded and asset.get('role') == 'bedroom_wallcloth_candidate')
            if not wallcloth and asset.get('role') not in ('warm_smooth_wall_candidate','warm_textured_wall_candidate','interior_wall'):
                continue
            mapped = {'Diffuse':'baseColor','Rough':'roughness','nor_gl':'normal'}
            paths,expected = {},{}
            for file in asset.get('files',[]):
                channel = mapped.get(file.get('map'))
                if channel:
                    texture = provider.parent/file['relpath']
                    if not texture.resolve().is_relative_to(provider.parent.resolve()):
                        raise ValueError('material_source_path_escapes_declared_source')
                    paths[channel] = str(texture)
                    expected[channel] = file.get('sha256')
                    watch.add(str(texture))
            scale,scale_provenance = _scale(asset.get('physical_size_m'),[1.5,1.5],'engineering_interior_wall_mapping_not_provider_measurement')
            descriptors.append({'material_id':'polyhaven:'+slug,'role':'interior_wall','source':'Poly Haven','license_value':manifest.get('license'),'source_url':asset.get('page_url'),'paths':paths,'expected':expected,'scale':scale,'scale_provenance':scale_provenance,'quality':asset,'provenance':{'source_manifest':str(provider),'source_manifest_sha256':_HASHES.digest(provider),'declared_role':asset.get('role'),'inventory_admission':'candidate_not_accepted'}})
            if wallcloth:
                descriptors[-1]['scale'] = [.3,.3]
                descriptors[-1]['scale_provenance'] = 'engineering_30cm_square_mapping_not_provider_measurement' if slug != 'rough_linen' else 'engineering_30cm_square_mapping_provider_page_approximately_0.3m_tall_not_exact_capture_measurement'
                descriptors[-1]['provenance'].update(surface_finish='fabric_wallcloth_appearance',wall_use_basis='engineering_opaque_wall_finish_from_registered_wallcloth_candidate_not_manufacturer_wallcovering_certification',license_evidence='https://polyhaven.com/license',provider_evidence_reviewed_on='2026-10-09',materialx_policy='native_MaterialX_not_imported; use_hash_verified_registered_JPG_channels_directly')
    manifest = json.loads((root/'registry/manifest.json').read_text())
    linked = {link.get('library_path') for link in manifest.get('links',[])}
    original = root/'materials/scenesmith_original'
    watch.add(str(original))
    for folder in sorted(original.iterdir()) if 'materials/scenesmith_original' in linked and original.is_dir() else []:
        if not folder.is_dir() or folder.name == 'embeddings':
            continue
        metadata_path = folder/'asset_metadata.json'
        watch.add(str(metadata_path))
        metadata = json.loads(metadata_path.read_text()) if metadata_path.is_file() else {}
        wall = any('interior wall' in str(tag).lower() for tag in metadata.get('tags',[]))
        wood = folder.name in AMBIENT_WOOD
        floor_role = 'floor_wet' if any(str(tag).lower() in ('wet floor','tile floor','floor tile') for tag in metadata.get('tags',[])) else 'floor_dry' if any(str(tag).lower() in ('floor','wood floor','dry floor') for tag in metadata.get('tags',[])) else None
        native_evidence = provider_evidence.get(folder.name) if expanded else None
        if native_evidence and not (wall or wood or floor_role):
            inferred, _ = admitted_role({'blender_material_name':folder.name,'source_kind':'ambientCG_registered_original'}, provider_evidence)
            floor_role = inferred if inferred in ('floor_dry','floor_wet') else None
        if not wall and not wood and not floor_role:
            continue
        watch.add(str(folder))
        files = list(folder.iterdir())
        patterns = {'baseColor':'_Color.','roughness':'_Roughness.','normal':'_NormalGL.'}
        paths = {}
        for channel,token in patterns.items():
            matches = sorted(path for path in files if path.name.startswith(folder.name+'_') and token in path.name and path.suffix.lower() in ('.jpg','.png','.jpeg','.tif','.tiff'))
            if matches:
                paths[channel] = str(matches[0])
                watch.add(str(matches[0]))
        if wood:
            evidence = AMBIENT_WOOD[folder.name]
            descriptors.append({'material_id':'ambientcg:'+folder.name,'role':'door_family','source':'ambientCG','license_value':'CC0-1.0','source_url':'https://ambientcg.com/view?id='+folder.name,'paths':paths,'scale':evidence['scale'],'scale_provenance':evidence['scale_scope'],'provenance':{'library_link':'materials/scenesmith_original','source_identity_basis':'official_asset_id_and_native_material_set_names','license_evidence':'https://docs.ambientcg.com/license/','provider_evidence_reviewed_on':'2026-10-09','source_technique':evidence['technique'],'inventory_admission':'linked_original_source_not_formally_promoted'}})
        elif wall or floor_role:
            scale,scale_provenance = _scale(metadata.get('texture_scale_m'),[1.5,1.5],'engineering_interior_wall_mapping_not_provider_measurement')
            if native_evidence and not metadata:
                size = [native_evidence.get('dimensionX'),native_evidence.get('dimensionY')]
                if all(isinstance(v,(int,float)) and v > 0 for v in size):
                    scale,scale_provenance = [v/100 for v in size],'provider_approximate_dimensions_cm_converted_to_metres'
                metadata = {'source':'ambientCG','source_license':'CC0-1.0','source_url':native_evidence['shortLink'],'tags':native_evidence['tags']}
            provenance = {'source_tags':metadata.get('tags'),'inventory_admission':'linked_original_source_not_formally_promoted'}
            if metadata_path.is_file():
                provenance.update(source_metadata=str(metadata_path),source_metadata_sha256=_HASHES.digest(metadata_path))
            else:
                from interior_material_evidence import EVIDENCE
                provenance.update(provider_asset_id=folder.name,provider_evidence_sha256=_HASHES.digest(EVIDENCE),library_link='materials/scenesmith_original',source_identity_basis='registered_original_collection_and_native_channels_and_official_identity_not_upstream_download_checksum')
            descriptors.append({'material_id':str(metadata.get('source','source')).lower().replace(' ','')+':'+folder.name,'role':floor_role or 'interior_wall','source':metadata.get('source'),'license_value':metadata.get('source_license'),'source_url':metadata.get('source_url'),'paths':paths,'scale':scale,'scale_provenance':scale_provenance,'quality':metadata,'provenance':provenance})
    if cache is not None:
        from uploaded_interior_materials import uploaded_descriptors
        uploaded, rejected = uploaded_descriptors(root,cache,watch,_HASHES,expanded=expanded)
        descriptors.extend(uploaded)
        return descriptors, rejected
    return descriptors


def prepare_material_catalog(library_root,cache_root,expanded=True):
    started = time.monotonic()
    root,cache = Path(library_root),Path(cache_root)
    root = root.absolute()
    cache.mkdir(parents=True,exist_ok=True)
    identity = {'library_root':str(root),'implementation_sha256':_HASHES.digest(__file__),'uploaded_adapter_sha256':_HASHES.digest(Path(__file__).with_name('uploaded_interior_materials.py')),'registry_sha256':{name:_HASHES.digest(root/'registry'/name) for name in ('manifest.json','supplemental_files.jsonl')}}
    from interior_material_evidence import EVIDENCE, decoded_content_identity
    identity['expanded'] = expanded
    identity['evidence_sha256'] = _HASHES.digest(EVIDENCE) if expanded else None
    identity['evidence_policy_sha256'] = _HASHES.digest(Path(__file__).with_name('interior_material_evidence.py'))
    key = fingerprint(identity)
    catalog,receipt = cache/('structural_material_catalog_'+key+'.json'),cache/('structural_material_catalog_'+key+'.receipt.json')
    with (cache/'structural_material_catalog.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if catalog.is_file() and receipt.is_file():
            try:
                saved = json.loads(receipt.read_text())
                valid = (
                    isinstance(saved,dict)
                    and saved.get('identity') == identity
                    and isinstance(saved.get('source_stats'),dict)
                    and bool(saved['source_stats'])
                    and isinstance(saved.get('eligible_pool_sizes'),dict)
                    and set(saved['eligible_pool_sizes']) == {'interior_wall','door_family','floor_dry','floor_wet'}
                    and all(type(size) is int and size >= 0 for size in saved['eligible_pool_sizes'].values())
                    and isinstance(saved.get('eligible_material_ids'),dict)
                    and all(isinstance(saved['eligible_material_ids'].get(role),list) and len(saved['eligible_material_ids'][role]) == size for role,size in saved['eligible_pool_sizes'].items())
                    and isinstance(saved.get('rejected'),list)
                    and saved.get('formal_registry_modified') is False
                    and saved.get('catalog_path') == str(catalog)
                    and all(isinstance(path,str) and (stat is None or (isinstance(stat,list) and len(stat) == 5 and all(type(value) is int for value in stat))) for path,stat in saved['source_stats'].items())
                    and saved.get('catalog_sha256') == _HASHES.digest(catalog)
                    and all(_stat(path) == stat for path,stat in saved['source_stats'].items())
                )
            except (OSError,ValueError,TypeError):
                valid = False
            if valid:
                payload=json.loads(catalog.read_text())
                evidence=saved.get('verified_source_hash_evidence',{})
                expected={}
                for pool in payload['pools'].values():
                    for item in pool:
                        for channel in item['channels'].values():
                            expected[channel['source_path']]=channel['sha256']
                            conversion=channel.get('conversion')
                            if conversion:expected[conversion['source_path']]=conversion['source_sha256']
                        provenance=item.get('source_provenance',{})
                        if provenance.get('source_metadata'):
                            expected[provenance['source_metadata']]=provenance['source_metadata_sha256']
                        for name in ('original_map_records',):
                            for channel in provenance.get(name,{}).values():
                                expected[channel['source_path']]=channel['sha256']
                try:
                    valid=bool(expected) and isinstance(evidence,dict) and set(evidence) == set(expected)
                    valid=valid and all(isinstance(evidence[path],dict)
                        and evidence[path].get('sha256') == digest
                        and evidence[path].get('hashed_stat') == saved['source_stats'].get(path)
                        and evidence[path].get('hashed_stat') == _stat(path)
                        for path,digest in expected.items())
                    if valid:
                        for path,record in evidence.items():_HASHES.seed_verified(path,record)
                except (OSError,ValueError,KeyError,TypeError):
                    valid=False
                if valid:
                    return catalog,{**saved,'cache_hit':True,'elapsed_s':round(time.monotonic()-started,3)}
        with (root/'registry/supplemental_files.jsonl').open() as handle:
            records = [json.loads(line) for line in handle if line.strip()]
        watch = set()
        descriptors, rejected = _descriptors(root,records,watch,cache,expanded=expanded)
        pools = {'interior_wall':[],'door_family':[],'floor_dry':[],'floor_wet':[]}
        for descriptor in descriptors:
            try:
                item = descriptor.get('_qualified_floor_item') or _item(**{name:value for name,value in descriptor.items() if name not in ('provenance','_qualified_floor_item')},provenance=descriptor.get('provenance'))
                if expanded and len({tuple(v['image_size']) for v in item['channels'].values()}) != 1:
                    raise ValueError('pbr_channel_dimensions_do_not_match')
                pools[item['role']].append(item)
            except (OSError,ValueError,TypeError) as error:
                rejected.append({'material_id':descriptor['material_id'],'role':descriptor['role'],'reason':str(error)})
        for role,pool in pools.items():
            unique,seen,providers = [],{},{}
            ordered = sorted(pool,key=lambda value:(-min(value['channels']['baseColor']['image_size']),value['material_id'])) if expanded else sorted(pool,key=lambda value:value['material_id'])
            for item in ordered:
                texture_identity = decoded_content_identity(item) if expanded else fingerprint({name:channel['sha256'] for name,channel in item['channels'].items()})
                if expanded:
                    item['decoded_content_sha256'] = texture_identity
                provider_id = item.get('source_provenance',{}).get('provider_asset_id') if expanded else None
                if provider_id and provider_id in providers:
                    rejected.append({'material_id':item['material_id'],'role':role,'reason':'same_provider_asset_other_resolution_as:'+providers[provider_id]})
                    continue
                if texture_identity in seen:
                    rejected.append({'material_id':item['material_id'],'role':role,'reason':'same_texture_content_as:'+seen[texture_identity]})
                else:
                    seen[texture_identity] = item['material_id']
                    if provider_id:providers[provider_id] = item['material_id']
                    unique.append(item)
            pools[role] = unique
        payload = {'schema':'rhg.structural_material_catalog.v1','identity':identity,'pools':pools,'rejected':rejected,'quality_measurements_fabricated':False}
        atomic_json(catalog,payload)
        report = {'identity':identity,'catalog_path':str(catalog),'catalog_sha256':_HASHES.digest(catalog),'source_stats':{path:_stat(path) for path in sorted(watch)},'eligible_pool_sizes':{role:len(pool) for role,pool in pools.items()},'eligible_material_ids':{role:[item['material_id'] for item in pool] for role,pool in pools.items()},'quality_tier_distribution':{role:{'unspecified':sum(item.get('quality_tier') is None for item in pool),'source_supplied':sum(item.get('quality_tier') is not None for item in pool)} for role,pool in pools.items()},'rejected':rejected,'supplemental_record_count':len(records),'cache_hit':False,'elapsed_s':round(time.monotonic()-started,3),'formal_registry_modified':False}
        retained_paths=set()
        for pool in pools.values():
            for item in pool:
                for channel in item['channels'].values():
                    retained_paths.add(channel['source_path'])
                    if channel.get('conversion'):retained_paths.add(channel['conversion']['source_path'])
                provenance=item.get('source_provenance',{})
                if provenance.get('source_metadata'):retained_paths.add(provenance['source_metadata'])
                retained_paths.update(channel['source_path'] for channel in provenance.get('original_map_records',{}).values())
        report['verified_source_hash_evidence']={path:_HASHES.evidence(path) for path in sorted(retained_paths)}
        if any(record is None for record in report['verified_source_hash_evidence'].values()):
            raise OSError('material catalog source changed after qualification')
        report['source_hash_evidence_scope']='SHA256_and_exact_stat_observed_before_and_after_hashing; identity_and_catalog_bound'
        atomic_json(receipt,report)
        return catalog,report


def children_wall_preference(item):
    """Rank qualified catalog members only; never synthesize/tint a source texture."""
    provenance=item.get('source_provenance',{})
    text=str(provenance.get('surface_finish','')).lower()
    tags={str(tag).casefold() for tag in provenance.get('provider_tags',[])}
    cloth='fabric' in text or 'wallcloth' in text
    damaged=bool(tags & {'damaged','mold','cracks','dirty'})
    # Existing registered wallcloth may carry color only in its texture.
    # Mean chroma ranks restrained color over gray without gender assumptions.
    from PIL import Image, ImageStat
    with Image.open(item['channels']['baseColor']['source_path']) as image:
        rgb=ImageStat.Stat(image.convert('RGB').resize((24,24))).mean
    chroma=(max(rgb)-min(rgb))/255
    brightness=sum(rgb)/(3*255)
    color_penalty=0 if .08 <= chroma <= .38 and .45 <= brightness <= .9 else 1
    return (int(damaged),0 if cloth else 1,color_penalty)


def select_structural_materials(catalog_path,scene_id,seed,counts,reuse_penalty=.75,*,wall_material_id=None,door_family_id=None,floor_plan=None,policy='legacy_weighted'):
    catalog_path = Path(catalog_path)
    catalog = json.loads(catalog_path.read_text())
    from children_room_policy import apply_children_room_policy, is_children_room
    floor_plan=apply_children_room_policy(floor_plan or {})
    manifest = {'schema':SCHEMA,'scene_id':scene_id,'seed':seed,'reuse_penalty':reuse_penalty,'initial_committed_counts':dict(counts),'catalog_path':str(catalog_path),'catalog_sha256':_HASHES.digest(catalog_path),'roles':{},'assignments':[],'usage_choices':[],'source_dependency_sha256':{},'furniture_materials_modified':False}
    room_floor_roles = {room['room_id']:'floor_wet' if room.get('room_type') in ('bathroom','kitchen','balcony') or room['room_id'] in ('bath','kitchen','balcony') else 'floor_dry' for room in (floor_plan or {}).get('rooms',[])}
    manifest['room_floor_roles'] = room_floor_roles
    room_walls={room['room_id']:room for room in floor_plan.get('rooms',[])
                if (is_children_room(room) and wall_material_id is None or room.get('wall_material_id'))
                and isinstance(room.get('bounds_m'),(list,tuple)) and len(room['bounds_m'])==4}
    wall_roles={'interior_wall__room__'+rid:room for rid,room in room_walls.items()}
    manifest['room_wall_roles']={rid:'interior_wall__room__'+rid for rid in room_walls}
    manifest['room_wall_bounds']={rid:list(room['bounds_m']) for rid,room in room_walls.items()}
    for role in ('interior_wall','door_family',*sorted(set(room_floor_roles.values())),*sorted(wall_roles)):
        pool,failed = [],[]
        for item in catalog['pools']['interior_wall' if role in wall_roles else role]:
            try:
                if any(_HASHES.digest(channel['source_path']) != channel['sha256'] or
                       (channel.get('conversion') and _HASHES.digest(channel['conversion']['source_path']) != channel['conversion']['source_sha256'])
                       for channel in item['channels'].values()):
                    raise ValueError('source_texture_revision_changed')
                pool.append(item)
            except (OSError,ValueError) as error:
                failed.append({'material_id':item['material_id'],'reason':str(error)})
        if not pool:
            raise ValueError('no eligible structural material for '+role+': '+json.dumps(failed))
        pool_identity = fingerprint(sorted([(item['material_id'],item['material_revision']) for item in pool]))
        weighted = []
        seed_identity = fingerprint(['structural_material_rng_v1',seed,scene_id,'dwelling_'+role+'_suite'])
        for item in sorted(pool,key=lambda row:row['material_id']):
            usage_id = 'structural_material:'+role+':'+item['family_id']
            legacy_content = 'material_sha256:'+fingerprint({name:channel['sha256'] for name,channel in item['channels'].items()})
            content = 'material_decoded_sha256:'+item['decoded_content_sha256'] if item.get('decoded_content_sha256') else legacy_content
            reuse = int(counts.get('content:'+content,counts.get(usage_id,0))) if policy == 'content_diverse_v1' else int(counts.get(usage_id,0))
            if policy == 'content_diverse_v1' and item.get('decoded_content_sha256'):
                reuse = max(reuse, int(counts.get('content:'+legacy_content,0)))
            weight = selection_weight(item,1,reuse,reuse_penalty)
            race = -math.log(max(1e-12,random.Random(seed_identity+item['material_id']).random()))/weight
            weighted.append((race,item['material_id'],item,{'material_id':item['material_id'],'family_id':item['family_id'],'usage_id':usage_id,'source_content_identity':content,'weight':weight,'race_key':race,'committed_reuse_count':reuse,'quality_tier':item.get('quality_tier'),'quality_weight':asset_quality_score_v16_101(item)}))
        weighted.sort(key=lambda row:(row[3]['committed_reuse_count'],*row[:2]) if policy == 'content_diverse_v1' else row[:2])
        requested = wall_material_id if role == 'interior_wall' else door_family_id if role == 'door_family' else None
        if role in wall_roles:
            requested=wall_roles[role].get('wall_material_id')
            weighted.sort(key=lambda row:(children_wall_preference(row[2]),row[3]['committed_reuse_count'],*row[:2]))
        choice = weighted[0]
        if requested is not None:
            matches = [row for row in weighted if row[2]['material_id'] == requested or (role == 'door_family' and row[2]['family_id'] == requested)]
            if len(matches) != 1:
                raise ValueError('requested_structural_material_unavailable: '+role+': '+str(requested))
            choice = matches[0]
        selected = copy.deepcopy(choice[2])
        selected.update(selection_reason='explicit_configuration_override' if requested is not None else 'seeded_quality_weighted_reuse_sampling',requested_material_or_family_id=requested)
        if role in wall_roles and requested is None:
            selected['selection_reason']='children_room_registered_wallcloth_soft_preference'
            selected['appearance_preference_rank']=children_wall_preference(selected)
        selected.update(eligible_pool_size=len(pool),eligible_pool_fingerprint=pool_identity,weighted_order=[row[3] for row in weighted],single_candidate_shortage=len(pool) == 1,seed_sha256=seed_identity,stable_surface_suite='dwelling_'+role+'_suite',rejected_current_sources=failed)
        if role == 'door_family':
            manifest['roles']['door_leaf'] = copy.deepcopy(selected)
            manifest['roles']['door_frame'] = copy.deepcopy(selected)
        else:
            manifest['roles'][role] = selected
        usage={'asset_id':choice[3]['usage_id'],'role':'structural_material_suite','family_id':selected['family_id'],'surface_role':role}
        if policy == 'content_diverse_v1':
            usage['source_content_identity']=choice[3]['source_content_identity']
        manifest['usage_choices'].append(usage)
        manifest['source_dependency_sha256'].update({channel['source_path']:channel['sha256'] for channel in selected['channels'].values()})
        manifest['source_dependency_sha256'].update({channel['conversion']['source_path']:channel['conversion']['source_sha256']
            for channel in selected['channels'].values() if channel.get('conversion')})
        manifest['source_dependency_sha256'].update({record['source_path']:record['sha256']
            for record in selected.get('source_provenance',{}).get('original_map_records',{}).values()})
    manifest['assignment_fingerprint'] = fingerprint({'scene_id':scene_id,'seed':seed,'roles':{role:{key:value for key,value in spec.items() if key not in ('weighted_order','rejected_current_sources')} for role,spec in manifest['roles'].items()}})
    return manifest


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--library-root',type=Path,required=True)
    parser.add_argument('--cache-root',type=Path,required=True)
    parser.add_argument('--no-expansion',action='store_true',help='Prepare the historical bounded catalog for a compatibility control')
    args = parser.parse_args()
    _,report = prepare_material_catalog(args.library_root,args.cache_root,expanded=not args.no_expansion)
    print(json.dumps(report,indent=2))
