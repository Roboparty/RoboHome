"""Read-only source pool; scene consumers never import or prepare new candidates."""
import copy,json,os,sqlite3
from pathlib import Path
from stage_checkpoint import HashMemo,atomic_json
from source_probe_contract import implementation_signature
from support_contact_cache import implementation_signature as support_signature

SCHEMA='rhg.prepared_asset_pool.v2'


def annotation_reference(path,config,memo):
    """Consume annotations sealed into the pool, without rebuilding their source ledger."""
    path=Path(path);receipt=json.loads(path.with_suffix('.receipt.json').read_text())
    if receipt.get('schema')!=SCHEMA or memo.digest(path)!=receipt['sha256']:
        raise ValueError('Prepared source pool integrity mismatch')
    identity=receipt['annotation_identity']
    if identity['snapshot_sha256']!=config['annotation_sha256']:
        raise ValueError('Prepared pool annotation snapshot changed; rebuild offline')
    expected=config.get('annotation_delivery_receipt_sha256')
    if identity.get('delivery_receipt_sha256')!=expected:
        raise ValueError('Prepared pool annotation delivery changed; rebuild offline')
    if expected and memo.digest(config['annotation_delivery_receipt'])!=expected:
        raise ValueError('Annotation delivery receipt integrity mismatch')
    return path,dict(identity,cache_hit=True,mode='sealed_prepared_pool',
        pool_sha256=receipt['sha256'],online_annotation_rebuild=False,
        legacy_annotation_consumed=receipt.get('legacy_annotation_consumed',True),
        source_attribute_release=receipt.get('source_attribute_release'),
        provenance=('source release bytes freshly measured; legacy index identity retained only for runtime compatibility'
                    if receipt.get('legacy_annotation_consumed') is False
                    else 'annotation decisions and source proofs are frozen in the verified pool'))

def load_candidates(path,roles,*,seed,scene_id,entities,helpers):
    from unified_asset_catalog import shortlist
    from bind_fixed_layout import prepare_counter_geometry_variants
    code=Path(__file__).resolve().parent;memo=HashMemo();path=Path(path)
    receipt=json.loads(path.with_suffix('.receipt.json').read_text())
    if receipt['schema']!=SCHEMA or memo.digest(path)!=receipt['sha256']:
        raise ValueError('Prepared source pool integrity mismatch')
    signature=implementation_signature(code,helpers)
    if receipt['importer_signature']!=signature or receipt['support_signature']!=support_signature(code,signature):
        raise ValueError('Prepared source pool importer changed; rebuild offline')
    if receipt['blender_version']!=os.environ.get('RHG_PREPARATION_BLENDER_VERSION'):
        raise ValueError('Prepared source pool Blender version changed')
    paths={'annotation_index_sha256':os.environ['RHG_ANNOTATION_INDEX'],
           'legacy_index_sha256':os.environ['RHG_ASSET_INDEX'],
           'explicit_sources_sha256':os.environ['RHG_FIXED_SOURCE_CANDIDATES']}
    for key,value in paths.items():
        if memo.digest(value)!=receipt['source_metadata_identity'][key]:
            raise ValueError('Prepared pool metadata changed: '+key)
    supplement={};supplement_receipt=None
    if os.environ.get('RHG_SUPPLEMENTAL_PREPARED_POOL'):
        extra=Path(os.environ['RHG_SUPPLEMENTAL_PREPARED_POOL'])
        supplement_receipt=json.loads(extra.with_suffix('.receipt.json').read_text())
        if (supplement_receipt['schema']!=SCHEMA or memo.digest(extra)!=supplement_receipt['sha256']
                or supplement_receipt['parent_pool_sha256']!=receipt['sha256']
                or supplement_receipt['importer_signature']!=signature
                or supplement_receipt['support_signature']!=support_signature(code,signature)
                or supplement_receipt['blender_version']!=receipt['blender_version']):
            raise ValueError('Supplemental source pool identity or qualification changed')
        with sqlite3.connect(extra.resolve().as_uri()+'?mode=ro',uri=True) as extra_db:
            supplement={key:(json.loads(c),g,s) for key,c,g,s in extra_db.execute('SELECT candidate_key,candidate_json,geometry_json,support_json FROM candidates')}
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True) as db:
        candidates=[json.loads(raw) for (raw,) in db.execute('SELECT candidate_json FROM candidates')]
        if set(supplement)&{c['pool_candidate_key'] for c in candidates}:
            raise ValueError('Supplemental source pool would overwrite an original variant')
        candidates.extend(row[0] for row in supplement.values())
        compatible=[]
        for row in candidates:
            if row.get('source_component_provenance'):
                desired=prepare_counter_geometry_variants([row],entities)[0]
                if desired['canonical_transform']!=row['canonical_transform']:continue
                row['source_geometry_variant']=desired.get('source_geometry_variant')
            compatible.append(row)
        # Only the small role working set is decoded from heavy source records.
        if os.environ.get('RHG_JOINT_REQUEST'):
            from joint_layout import load_request
            request=load_request(os.environ['RHG_JOINT_REQUEST'])
            requested={asset for row in request['furniture'] for asset in
                       ([row['asset_id']] if request['mode']=='locked' else row['candidate_asset_ids'])}
            candidates=[row for row in compatible if row['asset_id'] in requested]
            selection={'mode':'explicit_joint_request','requested_asset_ids':sorted(requested),
                       'returned_variants':len(candidates),'random_shortlist_applied':False}
        else:
            candidates,selection=shortlist(compatible,seed=seed,scene_id=scene_id,roles=roles,
                limit_per_role=int(os.environ.get('RHG_ACTIVATION_ROLE_BUDGET','48')),
                attempt=int(os.environ.get('RHG_PREPARED_POOL_ATTEMPT','0')))
        selected=[];geometry={};support={}
        for original in candidates:
            row=copy.deepcopy(original)
            if row['pool_candidate_key'] in supplement:raw=supplement[row['pool_candidate_key']][1:]
            else:raw=db.execute('SELECT geometry_json,support_json FROM candidates WHERE candidate_key=?',
                           (row['pool_candidate_key'],)).fetchone()
            geo,sup=map(json.loads,raw);geometry[geo['key']]=geo;support[sup['key']]=sup
            if geo.get('prepared_material_artifact') or geo.get('source_material_compatibility',{}).get('translated_materials'):
                if not geo.get('prepared_material_artifact',{}).get('acceptance'):
                    raise ValueError('Prepared MDL candidate lacks offline asset acceptance; reseal pool offline')
                row['prepared_material_artifact']=geo['prepared_material_artifact']
            row['source_support_geometry']=sup['source_support_geometry']
            selected.append(row)
    atomic_json(Path(os.environ['RHG_FIXED_GEOMETRY_PROBE']),{'schema':'real_asset_source_geometry_probe.v2',
        'probe_implementation_sha256':signature,'lookup':geometry,'records_are_summaries':True})
    atomic_json(Path(os.environ['RHG_FIXED_SUPPORT_PROBE']),{'schema':'source_support_probe.v1','records':list(support.values())})
    dimension=next((r['annotation_dimension_consumption'] for r in selected if r.get('annotation_dimension_consumption')), {})
    return selected,{'prepared_pool':{'path':str(path),'sha256':receipt['sha256'],'qualified_count':receipt['qualified_count'],
        'supplemental_pool':supplement_receipt,
        'selection':selection,'source_preparation_allowed':False,'dependency_validation':'selected_sources_before_assembly'},
        'annotation_overlay':{key:dimension.get(key) for key in ('snapshot_sha256','lookup_sha256')}}
