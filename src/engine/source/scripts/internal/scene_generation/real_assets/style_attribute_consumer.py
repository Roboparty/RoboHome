"""Read-only consumer of the shared rhg style attributes 1.x contract.

No annotation is created here. Missing evidence excludes a style-qualified
candidate, and is recorded as a reason, never converted to a zero score.
"""
import json
import math
from pathlib import Path

from stage_checkpoint import HashMemo
from functional_front_policy import requires_qualified_front, has_facing_relation

ACCEPTED_GEOMETRY = {'verified','measured'}
ACCEPTED_VISUAL = {'verified','inferred'}


def geometry_evidence_entity(entity):
    """View prior geometry evidence without undoing a verified semantic front."""
    resolution=entity.get('functional_front_resolution') or {}
    if not resolution or resolution.get('effective_axis')==resolution.get('prior_axis'):
        return entity
    evidence=entity.get('style_attribute_consumption') or {}
    if (resolution.get('policy')!='prefer_visual'
            or resolution.get('effective_axis')!=entity.get('canonical_front_axis')
            or resolution.get('prior_axis') not in {'+X','-X','+Y','-Y'}
            or resolution.get('source_sha256')!=entity.get('asset_sha256')
            or resolution.get('runtime_sha256')!=entity.get('runtime_sha256')
            or resolution.get('canonical_transform')!=entity.get('canonical_transform')
            or entity.get('uniform_scale')!=1.
            or evidence.get('evidence_verification')!='current_bytes_verified'
            or evidence.get('pool_candidate_key',evidence.get('record_id'))!=entity.get('pool_candidate_key')):
        raise ValueError('Semantic front lacks current source-bound visual evidence')
    return dict(entity,canonical_front_axis=resolution['prior_axis'])


def load_attribute_releases(path):
    """Read a release or an explicit set of independent, hash-pinned releases."""
    path=Path(path)
    if path.suffix!='.json':return AttributeRelease(path)
    value=json.loads(path.read_text())
    if value.get('schema') not in {'rhg.attribute_release_set.v1','rhg.attribute_release_catalog.v1'}:return AttributeRelease(path)
    memo=HashMemo();releases=[]
    for item in value['releases']:
        delivery=Path(item.get('delivery') or item['delivery_uri'])
        expected=item.get('sha256') or item['delivery_sha256']
        if memo.digest(delivery)!=expected:raise ValueError('Attribute delivery set member changed')
        releases.append(AttributeRelease(delivery))
    if not releases:raise ValueError('Attribute release set is empty')
    for ref in value.get('functional_patches',[]):
        patch_path=Path(ref['path'])
        if memo.digest(patch_path)!=ref['sha256']:raise ValueError('Functional attribute patch changed')
        patch=json.loads(patch_path.read_text())
        if patch.get('schema')!='rhg.functional_attribute_patch.v1':raise ValueError('Unsupported functional patch')
        for update in patch['records']:
            matches=[r.rows[update['record_id']] for r in releases if update['record_id'] in r.rows]
            if len(matches)!=1:raise ValueError('Functional patch has no unique source record')
            row=matches[0]
            for name in ('source','runtime','canonical_transform'):
                if row['identity'][name]['value']!=update['identity'][name]:
                    raise ValueError('Functional patch source identity changed')
            if set(update['attributes'])-{'functional_layout','shape_family'}:
                raise ValueError('Functional patch cannot replace geometry, materials or front evidence')
            row['attributes']=dict(row['attributes'],**update['attributes'])
            row['evidence_registry']=dict(row['evidence_registry'],**update['evidence_registry'])
            row['functional_patch_sha256']=ref['sha256']
    return AttributeReleaseSet(releases)


class AttributeReleaseSet:
    def __init__(self,releases):
        self.releases=releases;self.by_record={};self.by_candidate={}
        for release in releases:
            for key in release.rows:
                if key in self.by_record:raise ValueError('Independent attribute releases overlap: '+key)
                self.by_record[key]=release

    def consume(self,candidate,request,entity,*,verify_files=True):
        release=self.by_record.get(candidate.get('pool_candidate_key'))
        if release is None:
            from source_attribute_consumer import source_rows
            matches=[r for r in self.releases if r.source_catalog and source_rows(r,candidate)[0] is not None]
            if len(matches)>1:return None,'attribute_source_identity_ambiguous_across_releases'
            if not matches:return None,'shared_attribute_variant_missing'
            release=matches[0]
        self.by_candidate[candidate['pool_candidate_key']]=release
        result,reason=release.consume(candidate,request,entity,verify_files=verify_files)
        from functional_asset_policy import enabled
        if result is not None and enabled(request):
            row=release.used[candidate['pool_candidate_key']]
            try:
                for name in ('functional_layout','shape_family'):
                    if name in row['attributes']:
                        result[name]=release.field(row,'attributes',name,{'measured','verified','inferred'})
                        result['consumed_fields'].append(name)
                if row.get('functional_patch_sha256'):result['functional_patch_sha256']=row['functional_patch_sha256']
            except (ValueError,KeyError,OSError) as exc:return None,'functional_attribute_evidence:'+str(exc)
        return result,reason

    def placement_errors(self,candidate,pose,assigned,plan):
        return self.by_candidate[candidate['pool_candidate_key']].placement_errors(candidate,pose,assigned,plan)


def soft_style(request):
    value=request.get('style_policy','hard')
    if not isinstance(value,str) or value not in {'hard','soft'}:
        raise ValueError('style_policy must be hard or soft')
    return value=='soft'


def requires_style_evidence(request):
    desired=request.get('style') or {}
    return bool(desired) and (not soft_style(request) or any(desired.get(k) for k in ('materials','shape_terms','palette_hex')))


def combination_rejected(request,evidence,distance):
    return bool(evidence) and not soft_style(request) and distance>(request.get('style') or {}).get('maximum_combination_distance',.8)


def _soft_appearance(reader,row,desired):
    """Consume available real appearance; authored nonstyle requirements stay hard."""
    features={};missing=[];cost=0.
    for name,requirement in [('shape','shape_terms'),('materials','materials'),('colors','palette_hex')]:
        field=row['attributes'].get(name)
        unavailable=(field is None or field.get('status') in {'unknown','missing','pending','not_applicable'})
        if unavailable and not desired.get(requirement):
            missing.append(name);continue
        value=reader.field(row,'attributes',name,ACCEPTED_VISUAL,visual=True)
        if name in {'materials','colors'}:
            if value.get('appearance_status')!='inferred':raise ValueError('visual_material_or_color_appearance_unqualified')
            value=value['appearance'] if name=='materials' else value['rendered_appearance']
        features[name]=value
    if desired.get('materials'):
        materials={v['material_appearance'] for v in features['materials']['appearance']}
        if not materials.intersection(desired['materials']):raise ValueError('material_palette_incompatible')
    if desired.get('shape_terms'):
        shapes=' '.join([features['shape']['description'],*features['shape'].get('parts',[])]).lower()
        if not any(t.lower() in shapes for t in desired['shape_terms']):raise ValueError('shape_incompatible')
    if desired.get('palette_hex'):
        actual=[v['approx_hex'] for v in features['colors']['palette'] if v.get('approx_hex')]
        if not actual:raise ValueError('color_palette_unknown')
        distance=sum(min(color_distance(a,b) for b in desired['palette_hex']) for a in actual)/len(actual)
        if distance>desired.get('maximum_palette_distance',.65):raise ValueError('color_palette_incompatible')
        cost+=distance
    # combination_distance requires all three real feature structures.
    return cost,features if not missing else {},missing


class AttributeRelease:
    def __init__(self,path):
        self.path=Path(path);self.memo=HashMemo()
        delivery_path=self.path if self.path.name=='delivery.json' else self.path.parent/'delivery.json'
        if not delivery_path.is_file():raise ValueError('Shared attribute release requires a published delivery.json receipt')
        self.delivery=json.loads(delivery_path.read_text())
        artifact=self.delivery['artifacts']['records.jsonl']
        if self.path.name=='delivery.json':self.path=Path(artifact['uri'])
        if self.path.resolve()!=Path(artifact['uri']).resolve():raise ValueError('Attribute path differs from delivery receipt')
        self.sha256=self.memo.digest(self.path)
        if self.sha256!=artifact['sha256']:raise ValueError('Published attribute release hash mismatch')
        self.rows={};self.scope=None;self.used={};self.by_asset={}
        self.source_catalog = (self.delivery.get('release') == 'final_20261014_r9'
            or self.delivery.get('consumer_contract') == 'rhg.source_geometry_attributes.v1')
        self.verify_files=True
        import os
        index_cache=os.environ.get('RHG_ATTRIBUTE_INDEX_CACHE')
        if index_cache:
            from verified_attribute_index import load_indexed_rows
            try:
                self.rows,self.by_asset,self.scope=load_indexed_rows(
                    self.path,self.delivery,self.sha256,index_cache)
                return
            except OSError as exc:
                # Optional cache availability must not prevent normal reading.
                # Validation/identity ValueError remains a hard failure.
                import warnings
                self.index_cache_fallback_reason=type(exc).__name__+': '+str(exc)
                warnings.warn('Attribute index cache unavailable; using eager loader: '+
                    self.index_cache_fallback_reason,RuntimeWarning,stacklevel=2)
        with self.path.open() as stream:
            for line in stream:
                if not line.strip():continue
                row=json.loads(line)
                if row.get('schema_version')!='1.0.0':
                    raise ValueError('Unsupported shared attribute schema version')
                if self.scope is not None and row['scope_sha256']!=self.scope:
                    raise ValueError('Mixed attribute scopes')
                self.scope=row['scope_sha256']
                if self.scope!=self.delivery['scope_sha256']:raise ValueError('Attribute record scope differs from release receipt')
                if row['record_id'] in self.rows:raise ValueError('Duplicate attribute record_id')
                self.rows[row['record_id']]=row
                self.by_asset.setdefault(row['asset_id'],[]).append(row)

    def field(self,row,section,name,statuses,visual=False):
        field=row[section][name] if section else row[name]
        if field['status'] not in statuses or field['value'] is None:
            raise ValueError(name+':'+field['status'])
        if not field.get('evidence'):raise ValueError(name+':missing_evidence')
        kinds=[]
        for key in field['evidence']:
            item=row['evidence_registry'][key];uri=item['uri']
            if self.verify_files and (not Path(uri).is_file() or self.memo.digest(uri)!=item['sha256']):
                raise ValueError(name+':evidence_hash_mismatch')
            kinds.append(item['kind'])
        if visual and not any(any(term in kind.lower() for term in ('render','image','visual','vlm')) for kind in kinds):
            raise ValueError(name+':actual_material_image_evidence_required')
        if visual:
            images=[v for v in row['evidence_registry'].values() if v['kind'] in {'source_material_render','actual_source_material_image'}]
            if not images:raise ValueError(name+':source_material_images_missing')
            for item in images:
                if self.verify_files and (not Path(item['uri']).is_file() or self.memo.digest(item['uri'])!=item['sha256']):
                    raise ValueError(name+':source_material_image_changed')
        return field['value']

    def consume(self,candidate,request,entity,*,verify_files=True):
        try:soft=soft_style(request)
        except ValueError as error:return None,'attribute_evidence:'+str(error)
        source_base=None
        if soft and self.source_catalog:
            from source_attribute_consumer import consume
            source_base,reason=consume(self,candidate,request,entity,verify_files)
            if reason:return None,reason
            if not request.get('style') and not request.get('require_verified_usage_space'):
                return dict(source_base,style_policy='soft',style_qualification='not_established'),None
        if self.source_catalog and not request.get('style') and not request.get('require_verified_usage_space'):
            from source_attribute_consumer import consume
            return consume(self,candidate,request,entity,verify_files)
        self.verify_files=verify_files
        key=candidate.get('pool_candidate_key');row=self.rows.get(key)
        if self.source_catalog:
            from source_attribute_consumer import source_rows
            row,reason=source_rows(self,candidate)
            if reason:return None,reason
        if row is None:return None,'shared_attribute_variant_missing'
        try:
            if row['asset_id']!=candidate['asset_id']:raise ValueError('asset_id_mismatch')
            if row['processing']['pool_status']!='prepared':raise ValueError('source_not_prepared_or_quarantined')
            source=self.field(row,'identity','source',ACCEPTED_GEOMETRY)
            runtime=self.field(row,'identity','runtime',ACCEPTED_GEOMETRY)
            transform=self.field(row,'identity','canonical_transform',ACCEPTED_GEOMETRY)
            for value,path,expected in ((source,candidate['canonical_path'],candidate.get('asset_sha256')),(runtime,candidate.get('runtime_path') or candidate['canonical_path'],candidate.get('runtime_sha256') or candidate.get('asset_sha256'))):
                if not isinstance(value,dict) or value.get('sha256')!=expected or (verify_files and expected!=self.memo.digest(path)):
                    raise ValueError('source_or_runtime_identity_mismatch')
            matrix=transform.get('matrix_row_major') if isinstance(transform,dict) else transform
            if matrix!=candidate.get('canonical_transform'):raise ValueError('canonical_transform_mismatch')
            if not isinstance(transform,dict) or (transform.get('units'),transform.get('up_axis'),transform.get('handedness'))!=('m','Z','right'):
                raise ValueError('unsupported_canonical_unit_axis_contract')
            self.field(row,None,'scope',ACCEPTED_GEOMETRY)
            dependencies=self.field(row,'identity','dependencies',ACCEPTED_GEOMETRY)
            if isinstance(dependencies,list):
                for dependency in dependencies:
                    if verify_files and self.memo.digest(dependency['uri'])!=dependency['sha256']:raise ValueError('dependency_identity_mismatch')
            else:raise ValueError('unsupported_dependency_value_shape')
            geom=self.field(row,'attributes','geometry',ACCEPTED_GEOMETRY)
            if len(geom['dimensions_xyz_m'])!=3 or any(abs(a-b)>.002 for a,b in zip(geom['dimensions_xyz_m'],candidate['dimensions_m'])):
                raise ValueError('measured_dimensions_mismatch')
            directional=requires_qualified_front(request,entity)
            front_field=row['attributes']['functional_front'];front_value=front_field.get('value') or {}
            visual=front_value.get('visual',{}) if isinstance(front_value,dict) else {}
            axis=(visual.get('axis') or front_value.get('axis')) if isinstance(front_value,dict) else front_value
            front_status=('inferred' if axis in {'+X','-X','+Y','-Y'} else
                          'no_unique_front' if axis in {'radial','no_unique_front'} else
                          'ambiguous' if axis=='ambiguous' else
                          'not_applicable' if front_field['status']=='not_applicable' else 'unknown')
            front_resolution={'status':front_status,'visual_axis':axis,'prior_axis':candidate.get('canonical_front_axis'),
                'original_field_status':front_field['status'],'geometry_transform_changed':False,'extra_rotation_applied':False}
            if directional:
                policy=request.get('functional_front_policy','legacy_strict')
                from source_attribute_consumer import qualified_front_value
                front,axis=qualified_front_value(self,row,source,runtime,transform)
                if front_status not in {'inferred','no_unique_front'}:raise ValueError('functional_front_'+front_status)
                prior=(candidate.get('functional_front_resolution') or {}).get('prior_axis',candidate.get('canonical_front_axis'))
                if front_status=='no_unique_front':
                    if has_facing_relation(request,entity):raise ValueError('functional_front_unique_axis_required_by_faces_relation')
                else:
                    if policy=='legacy_strict' and axis!=prior:raise ValueError('functional_front_conflict')
                    front_resolution['effective_axis']=axis
                front_resolution.update(prior_axis=prior,policy=policy,
                    axis_frame=front['axis_frame'],
                    source_sha256=source['sha256'],runtime_sha256=runtime['sha256'],canonical_transform=matrix,
                    resolution=('no_unique_front_from_source_evidence' if front_status=='no_unique_front' else
                                'visual_priority_over_prior_declaration' if axis!=prior else 'consistent_with_prior_declaration'))
            unknown={name:f['status'] for name,f in row['attributes'].items() if f['status'] in {'unknown','conflict','failed'}}
            support_value=None
            if row['attributes']['support']['status'] in ACCEPTED_GEOMETRY:
                support_value=self.field(row,'attributes','support',ACCEPTED_GEOMETRY)
            # Wall mounting and surface support require their own qualified
            # evidence; visual inference does not become engineering approval.
            if entity.get('supported_by_entity_id') or entity.get('support_entity_id'):
                self.field(row,'attributes','support',ACCEPTED_GEOMETRY)
            desired=request.get('style') or {}
            cost=0.;features={}
            if desired:
                pipeline=candidate.get('source_material_pipeline_sha256')
                if pipeline:
                    ref=row['evidence_registry'].get('render')
                    if not ref:raise ValueError('source_material_pipeline_evidence_missing')
                    if verify_files and self.memo.digest(ref['uri'])!=ref['sha256']:raise ValueError('material_render_receipt_changed')
                    rendered=json.loads(Path(ref['uri']).read_text())
                    if rendered.get('material_compatibility',{}).get('material_pipeline_sha256')!=pipeline:
                        raise ValueError('style_images_from_different_material_pipeline')
                installation=self.field(row,'attributes','installation',ACCEPTED_GEOMETRY|{'inferred'})
                mode=installation.get('type')
                if mode not in {'floor','wall','ceiling','surface','built_in'}:raise ValueError('installation_unknown')
                parent=entity.get('supported_by_entity_id') or entity.get('support_entity_id')
                floor_support=(not parent and entity.get('room_id') is not None
                               and 'base_z_m' in entity and abs(float(entity['base_z_m']))<=.005)
                if not parent and mode=='surface' and not floor_support:raise ValueError('surface_asset_requires_explicit_support_parent')
                if mode=='wall' and not entity.get('wall_anchor'):raise ValueError('wall_asset_requires_explicit_installation')
                from source_support import support_mode
                intended=support_mode(entity)
                if intended=='wall' and mode not in {'wall','built_in'}:
                    raise ValueError('installation_type_'+mode+'_incompatible_with_wall_relation')
                if intended=='surface' and mode not in {'surface','built_in'}:
                    raise ValueError('installation_type_'+mode+'_incompatible_with_surface_relation')
                if intended=='inset_sink' and mode not in {'surface','built_in'}:
                    raise ValueError('installation_type_'+mode+'_incompatible_with_inset_sink_relation')
                quality=self.field(row,'attributes','quality',ACCEPTED_GEOMETRY)
                appearance=quality.get('appearance_review') or {}
                if (quality.get('source_import',{}).get('status')!='verified' or
                    quality.get('material_completeness',{}).get('status')!='verified' or
                    not appearance.get('appearance_readable') or appearance.get('suspected_missing_material') or appearance.get('cropped')):
                    raise ValueError('source_material_or_appearance_quality_unqualified')
                if soft:
                    cost,features,soft_missing=_soft_appearance(self,row,desired)
                else:
                    for name in ('style','shape','materials','colors'):
                        features[name]=self.field(row,'attributes',name,ACCEPTED_VISUAL,visual=True)
                    # Contract 1.0.0 explicitly separates visual appearance from
                    # authored shader/color facts. Only appearance informs style.
                    if features['materials'].get('appearance_status')!='inferred' or features['colors'].get('appearance_status')!='inferred':
                        raise ValueError('visual_material_or_color_appearance_unqualified')
                    features['materials']=features['materials']['appearance']
                    features['colors']=features['colors']['rendered_appearance']
                    scores={v['name']:float(v['score']) for v in features['style']['labels']}
                    compatible=desired.get('compatible_labels') or {desired['name']:1.0}
                    assessed=[(scores[name]*float(weight),name,float(weight),scores[name]) for name,weight in compatible.items() if name in scores]
                    if not assessed:raise ValueError('requested_style_family_not_assessed')
                    score,matched_label,label_weight,observed_score=max(assessed)
                    if score<float(desired.get('minimum_compatibility',.4)):raise ValueError('style_incompatible')
                    cost=1-score
                    features['target_style_compatibility']={'target':desired['name'],'matched_source_label':matched_label,
                        'published_score':observed_score,'declared_target_weight':label_weight,'derived_compatibility':score}
                    materials={v['material_appearance'] for v in features['materials']['appearance']}
                    if desired.get('materials') and not materials.intersection(desired['materials']):raise ValueError('material_palette_incompatible')
                    shapes=' '.join([features['shape']['description'],*features['shape'].get('parts',[])]).lower()
                    if desired.get('shape_terms') and not any(t.lower() in shapes for t in desired['shape_terms']):raise ValueError('shape_incompatible')
                    if desired.get('palette_hex'):
                        actual=[v['approx_hex'] for v in features['colors']['palette'] if v.get('approx_hex')]
                        if not actual:raise ValueError('color_palette_unknown')
                        distances=[min(color_distance(a,b) for b in desired['palette_hex']) for a in actual]
                        distance=sum(distances)/len(distances)
                        if distance>desired.get('maximum_palette_distance',.65):raise ValueError('color_palette_incompatible')
                        cost+=distance
            if request.get('require_verified_usage_space',False):
                self.field(row,'attributes','usage_space',ACCEPTED_GEOMETRY)
                self.field(row,'attributes','opening_envelope',ACCEPTED_GEOMETRY|{'not_applicable'})
            result={'record_id':row['record_id'],'pool_candidate_key':key,'release_sha256':self.sha256,'scope_sha256':self.scope,
                    'release_status':self.delivery['status'],'release_name':self.delivery['release'],
                    'evidence_verification':'current_bytes_verified' if verify_files else 'sealed_release_metadata_only_pending_selection',
                    'field_statuses':{n:v['status'] for n,v in row['attributes'].items()},
                    'unknown_fields':unknown,'cost':cost,'features':features,
                    'functional_front_resolution':front_resolution,
                    'measured_support_planes':(support_value or {}).get('upward_planes',[]),
                    'measured_geometry':geom,'scope':row['scope']['value'],
                    'physical_qualification':'not_established_by_layout'}
            if soft:
                if source_base:result=dict(source_base,**result)
                result.update(style_policy='soft',style_qualification='not_established',
                    soft_appearance_missing=soft_missing if desired else [])
            self.used[key]=row
            return result,None
        except (KeyError,ValueError,TypeError,OSError) as error:
            return None,'attribute_evidence:'+str(error)

    def placement_errors(self,candidate,pose,assigned,plan):
        # Consume numerical local envelopes only when the shared record certifies
        # them. Unknown envelopes stay explicit in the consumption receipt.
        from real_dimension_layout import intersection,bounds
        from source_support import transform_polygon
        row=self.used.get(candidate['pool_candidate_key']);errors=[]
        from opening_volume_layout import placement_errors as opening_errors
        opening=row['attributes'].get('opening_envelope',{}) if row else {}
        qualified=opening.get('value') if opening.get('status') in ACCEPTED_GEOMETRY else None
        errors.extend(opening_errors(qualified,pose,assigned,plan))
        if row is None:return errors
        for name in ('usage_space','opening_envelope'):
            field=row['attributes'][name]
            if field['status'] not in ACCEPTED_GEOMETRY:continue
            value=field['value']
            for polygon in value.get('polygons_xy_m',[]) if isinstance(value,dict) else []:
                points=transform_polygon(polygon,pose)
                box=[min(p[i] for p in points) for i in range(2)]+[max(p[i] for p in points) for i in range(2)]
                inner=pose['_inner']
                if any((box[i]<inner[i] if i<2 else box[i]>inner[i]) for i in range(4)):
                    errors.append({'reason':name+'_outside_room'})
                for other in assigned.values():
                    if other['room_id']==pose['room_id'] and intersection(box,bounds(other))>1e-5:
                        errors.append({'reason':name+'_blocked','other':other['entity_id']})
        return errors


def color_distance(a,b):
    def rgb(value):
        value=value.lstrip('#')
        if len(value)!=6:raise ValueError('Invalid palette hex')
        return [int(value[i:i+2],16)/255 for i in (0,2,4)]
    return math.dist(rgb(a),rgb(b))/math.sqrt(3)


def combination_distance(a,b):
    """Transparent soft coherence cost over appearance, color and visible parts."""
    if not a or not b or not a.get('features') or not b.get('features'):return 0.
    fa,fb=a['features'],b['features']
    ma={v['material_appearance'] for v in fa['materials']['appearance']}
    mb={v['material_appearance'] for v in fb['materials']['appearance']}
    material=1-len(ma&mb)/max(1,len(ma|mb))
    ca=[v['approx_hex'] for v in fa['colors']['palette'] if v.get('approx_hex')]
    cb=[v['approx_hex'] for v in fb['colors']['palette'] if v.get('approx_hex')]
    color=sum(min(color_distance(x,y) for y in cb) for x in ca)/len(ca) if ca and cb else 1.
    # Shape compatibility uses authored visual descriptors, not filenames.
    terms={'rounded','angular','slender','bulky','curved','straight','ornate','plain','tapered','rectangular'}
    sa=set(fa['shape']['description'].lower().split())&terms
    sb=set(fb['shape']['description'].lower().split())&terms
    shape=1-len(sa&sb)/max(1,len(sa|sb)) if sa and sb else .5
    return .4*material+.4*color+.2*shape
