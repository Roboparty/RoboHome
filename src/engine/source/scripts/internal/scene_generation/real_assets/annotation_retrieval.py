"""Read generated annotations for retrieval and bounded real-asset replacement."""
from __future__ import annotations

import argparse
import copy
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import time

IDENTITY = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
Y_TO_Z = [1,0,0,0,0,0,-1,0,0,1,0,0,0,0,0,1]
SUPPORTED = {'.usd','.usda','.usdc','.usdz','.glb','.gltf'}
ALIASES = {'couch':'sofa','tv':'television','nightstand':'side_table','bedside_table':'side_table',
           'tea_table':'coffee_table','bookshelf':'bookcase','closet':'wardrobe',
           'kitchen_wall_cabinet':'upper_cabinet','wall_cabinet':'upper_cabinet','kitchen_upper_cabinet':'upper_cabinet',
           'base_cabinet':'kitchen_counter','kitchen_base_cabinet':'kitchen_counter','dressing_table':'vanity',
           'mug':'cup','carpet':'rug','stovetop':'cooktop'}
AXES = {'+X':[1,0,0],'-X':[-1,0,0],'+Y':[0,1,0],'-Y':[0,-1,0],'+Z':[0,0,1],'-Z':[0,0,-1]}


def _hash(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(4*1024*1024),b''):
            digest.update(block)
    return digest.hexdigest()


def _valid_numbers(value, length, positive=False):
    return (isinstance(value,list) and len(value)==length
            and all(not isinstance(v,bool) and isinstance(v,(int,float)) and math.isfinite(v)
                    and (not positive or v>0) for v in value))


def _blocked(status):
    return any(token in str(status).lower() for token in ('blocked','conflict','rejected','fail'))


def _role(value):
    raw=str(value or '').strip().lower().replace(' ','_')
    if raw.endswith('_general'):
        raw=raw[:-8]
    return ALIASES.get(raw,raw)


def _multiply_vector(matrix, vector):
    return [sum(matrix[4*i+j]*vector[j] for j in range(3)) for i in range(3)]


def _inverse3(matrix):
    a,b,c,d,e,f,g,h,i=[matrix[k] for k in (0,1,2,4,5,6,8,9,10)]
    determinant=a*(e*i-f*h)-b*(d*i-f*g)+c*(d*h-e*g)
    if abs(determinant)<1e-12:
        raise ValueError('singular coordinate transform')
    values=[e*i-f*h,c*h-b*i,b*f-c*e,f*g-d*i,a*i-c*g,c*d-a*f,d*h-e*g,b*g-a*h,a*e-b*d]
    result=list(IDENTITY)
    for key,value in zip((0,1,2,4,5,6,8,9,10),values):
        result[key]=value/determinant
    return result


def _multiply4(left, right):
    return [sum(left[4*row+k]*right[4*k+column] for k in range(4))
            for row in range(4) for column in range(4)]


def _horizontal(vector):
    norm=math.sqrt(sum(v*v for v in vector))
    if norm<=1e-12 or abs(vector[2])/norm>1e-6:
        return None
    for axis in ('+X','-X','+Y','-Y'):
        if sum(a*b for a,b in zip(vector,AXES[axis]))/norm>1-1e-6:
            return axis
    return None


def _compact(record):
    result=copy.deepcopy({key:value for key,value in record.items() if key!='field_values'})
    result.pop('runtime_evidence',None)
    fields=record.get('field_values') or {}
    result['field_values']={key:copy.deepcopy(fields[key]) for key in
        ('semantic','function','dimensions','direction','asset_entry','coordinate_transform','units_and_up_axis') if key in fields}
    pivot=fields.get('pivot_and_hierarchy') or {}
    result['field_values']['pivot_and_hierarchy']={key:copy.deepcopy(pivot[key]) for key in ('pivot_m','parent_asset_id','external_parent_verified') if key in pivot}
    return result


def build_candidate(record, role=None):
    fields=record.get('field_values') or {}
    states=record.get('annotation_status') or {}
    semantic=fields.get('semantic') or {}
    function=fields.get('function') or {}
    role_sources={}
    if not _blocked(states.get('semantic')):
        role_sources['semantic']={_role(v) for v in (record.get('canonical_role'),record.get('primary_role'),record.get('category'),semantic.get('fine_type')) if v}
    if not _blocked(states.get('function')):
        role_sources['function']={_role(v) for v in (record.get('functional_slots') or function.get('functional_slots') or []) if isinstance(v,str)}
    roles=sorted(set().union(*role_sources.values()) if role_sources else set())
    dims=record.get('dimensions_m')
    direction=record.get('direction_annotation') or fields.get('direction') or {}
    units=record.get('units_and_up_axis') or fields.get('units_and_up_axis') or {}
    coordinates=fields.get('coordinate_transform') or {}
    matrix=coordinates.get('source_to_canonical') or coordinates.get('source_to_offline_canonical') or record.get('canonical_transform')
    blockers=[]
    if not _valid_numbers(matrix,16):
        blockers.append('coordinate_transform_unresolved')
        matrix=None
    elif not math.isclose(matrix[15],1) or any(abs(matrix[k])>1e-9 for k in (12,13,14)):
        blockers.append('coordinate_transform_not_affine')
    else:
        try:
            _inverse3(matrix)
        except ValueError:
            blockers.append('coordinate_transform_singular')
    suffix=Path(record.get('canonical_path') or '').suffix.lower()
    if suffix not in SUPPORTED:
        blockers.append('runtime_entry_requires_supported_derivative')
    if not _valid_numbers(dims,3,positive=True) or _blocked(states.get('dimensions')):
        blockers.append('dimensions_unresolved')
    up=str(units.get('up_axis') or '').upper()
    metric=units.get('meters_per_unit')
    valid_metric=not isinstance(metric,bool) and isinstance(metric,(int,float)) and math.isfinite(metric) and metric>0
    if up not in ('Y','Z') or not valid_metric:
        blockers.append('units_up_axis_unresolved')
    importer=list(Y_TO_Z if suffix in ('.glb','.gltf') or up=='Y' else IDENTITY)
    # The compositor removes the importer's basis before applying the native
    # source-to-canonical transform, so it must not be pre-corrected here.
    if suffix.startswith('.usd') and valid_metric:
        for key in (0,1,2,4,5,6,8,9,10):
            importer[key]*=metric
    orientation_field=None
    orientation_mapping='front_axis_preserved'
    axis=None
    yaw_reference=False
    requested=_role(role or record.get('canonical_role') or record.get('category'))
    preferred={'television':'screen_front_axis','bed':'head_axis','cabinet':'door_front_axis',
               'wardrobe':'door_front_axis','upper_cabinet':'door_front_axis','kitchen_counter':'door_front_axis'}.get(requested)
    frame=direction.get('axis_frame') or ''
    if not _blocked(states.get('direction')) and matrix:
        for field in dict.fromkeys([preferred,'functional_front_axis','front_axis','overlay_front_axis','render_front_axis']):
            if not field:
                continue
            raw=direction.get(field)
            if field in ('front_axis','functional_front_axis') and raw not in AXES:
                raw=record.get(field)
            if raw not in AXES:
                continue
            value_frame=direction.get('overlay_frame') if field=='overlay_front_axis' else frame
            vector=AXES[raw]
            if value_frame in ('right_handed_Z_up_X_preserved','canonical','canonical_frame','canonical_X_Y_Z_extents'):
                pass
            elif value_frame=='Blender_imported_world_Z_up':
                vector=_multiply_vector(matrix,_multiply_vector(_inverse3(importer),vector))
            elif str(value_frame).startswith('native_') or value_frame=='registry_declared_frame_not_verified':
                vector=_multiply_vector(matrix,vector)
            else:
                continue
            # RHG's bed adapter rotates the foot-facing front by 180 degrees
            # so the head faces the slot contract. Keep that convention.
            if field=='head_axis':
                vector=[-value for value in vector]
                orientation_mapping='head_axis_negated_to_bed_foot_front'
            axis=_horizontal(vector)
            if axis:
                orientation_field=field
                break
        if not axis and direction.get('orientation_policy')=='symmetric':
            axis='+Y'
            yaw_reference=True
            orientation_field='explicit_symmetric_strategy'
    if not axis:
        blockers.append('placement_direction_unresolved')
    runtime_matrix=matrix
    if matrix and suffix.startswith('.usd'):
        runtime_matrix=_multiply4(matrix,_inverse3(importer))
    return {'asset_id':record['asset_id'],'source':record.get('source'),'category':record.get('category'),
            'normalized_category':record.get('category'),'display_name':record.get('display_name'),
            'description':record.get('description'),'canonical_path':record.get('canonical_path'),
            'suffix':suffix,'dimensions_m':copy.deepcopy(dims),'canonical_transform':copy.deepcopy(runtime_matrix),
            'canonical_front_axis':axis,'units':'m','up_axis':'Z',
            'functional_slots':copy.deepcopy(record.get('functional_slots') or function.get('functional_slots') or []),
            'annotation_function_tags':([] if _blocked(states.get('function')) else copy.deepcopy(record.get('function_tags') or function.get('function_tags') or [])),
            'annotation_roles':roles,'annotation_role_sources':{key:sorted(value) for key,value in role_sources.items()},
            'annotation_status':copy.deepcopy(states),'annotation_source':copy.deepcopy(record.get('annotation_source')),
            'annotation_replacement_blockers':blockers,'annotation_field_values':copy.deepcopy(fields),
            'annotation_import_contract':{'schema':'rhg.generated_annotation_import.v1','orientation_field':orientation_field,
                'orientation_mapping':orientation_mapping,
                'axis_frame':frame,'orientation_status':states.get('direction'),'yaw_reference_only':yaw_reference,
                'scope':'static_preview_placement_not_physical_affordance','source_to_canonical':copy.deepcopy(matrix),
                'importer_source_to_blender':importer,'source_up_axis':up,'source_meters_per_unit':metric,
                'compositor_transform':copy.deepcopy(runtime_matrix),
                'dimensions_status':states.get('dimensions'),'formal_acceptance_promoted':False},
            'quality_score':.5,
            'provisional_geometry_dimensions':True,'oneoff_validation_required':True}


class AnnotationIndex:
    def __init__(self,path):
        self.path=Path(path).resolve()
        self._records=None

    def _connect(self):
        return sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True)

    def count(self):
        with self._connect() as db:
            return db.execute('SELECT count(*) FROM completed_annotations').fetchone()[0]

    def get(self,asset_id):
        with self._connect() as db:
            row=db.execute('SELECT record_json FROM completed_annotations WHERE asset_id=?',(asset_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def records(self):
        if self._records is None:
            with self._connect() as db:
                self._records=[_compact(json.loads(row[0])) for row in db.execute('SELECT record_json FROM completed_annotations ORDER BY asset_id')]
        return self._records

    def search(self,role,dimensions_m=None,limit=20,*,function_tags=(),text=None):
        if type(limit) is not int or limit<1:
            raise ValueError('limit must be positive')
        requested=_role(role)
        if dimensions_m is not None and not _valid_numbers(dimensions_m,3,positive=True):
            raise ValueError('dimensions_m must contain three positive finite numbers')
        rows=[]
        for record in self.records():
            item=build_candidate(record,role=requested)
            roles=set(item['annotation_roles'])
            if requested not in roles and not (requested=='dining_chair' and 'chair' in roles):
                continue
            if not set(map(_role,function_tags)).issubset(set(map(_role,item['annotation_function_tags']))):
                continue
            if text:
                description=' '.join(str(item.get(key) or '') for key in ('description','category','display_name')).casefold()
                if not all(word in description for word in str(text).casefold().split()):
                    continue
            status=item['annotation_status']
            fit=0
            dims=item['dimensions_m']
            if dimensions_m is not None:
                fit=(-sum(abs(math.log(a/b)) for a,b in zip(dims,dimensions_m))
                     if _valid_numbers(dims,3,True) else -100)
            components={'role_match':1,'dimension_fit':fit,'confirmed_references':sum(v=='confirmed' for v in status.values())/8,
                        'replacement_contract':.25 if not item['annotation_replacement_blockers'] else 0}
            item['retrieval_score_components']=components
            item['retrieval_score']=sum(components.values())
            rows.append(item)
        return sorted(rows,key=lambda item:(-item['retrieval_score'],item['asset_id']))[:limit]


def merge_candidates(existing,index_path,cache_dir,*,adopt_placement_contract=False):
    from stage_checkpoint import atomic_json, fingerprint
    started=time.monotonic()
    identity={'schema':1,'index_sha256':_hash(index_path),'reader_sha256':_hash(__file__)}
    cache=Path(cache_dir)
    cache.mkdir(parents=True,exist_ok=True)
    path=cache/('generated_annotations_'+fingerprint(identity)+'.json')
    receipt=Path(str(path)+'.receipt.json')
    hit=False
    if path.is_file() and receipt.is_file():
        saved=json.loads(receipt.read_text())
        if saved.get('identity')==identity and saved.get('sha256')==_hash(path):
            records=json.loads(path.read_text())
            hit=True
    if not hit:
        records=[build_candidate(record) for record in AnnotationIndex(index_path).records()]
        atomic_json(path,records)
        atomic_json(receipt,{'identity':identity,'sha256':_hash(path)})
    matched={}
    for item in existing:
        matched.setdefault((item['asset_id'],item.get('canonical_path')),[]).append(item)
    result=list(existing)
    reused=0
    for annotation in records:
        prior=matched.get((annotation['asset_id'],annotation.get('canonical_path'))) or []
        if not prior:
            result.append(annotation)
            continue
        for item in prior:
            # Derivatives retain their own transform, front and material provenance.
            for key in ('annotation_roles','annotation_role_sources','annotation_status','annotation_source',
                        'annotation_function_tags','functional_slots','description','annotation_field_values'):
                item[key]=copy.deepcopy(annotation[key])
            item['annotation_retrieval_reference']=True
            if (adopt_placement_contract and not annotation['annotation_replacement_blockers']
                    and not item.get('source_component_provenance')
                    and not item.get('source_derivation_provenance')
                    and (not item.get('runtime_path') or item['runtime_path'] == item.get('canonical_path'))):
                for key in ('dimensions_m','canonical_transform','canonical_front_axis','units','up_axis',
                            'annotation_import_contract','annotation_replacement_blockers','provisional_geometry_dimensions'):
                    item[key] = copy.deepcopy(annotation[key])
                item['annotation_placement_contract_adopted'] = True
            reused+=1
    return result,{'schema':'rhg.generated_annotation_retrieval.v1','completed_annotation_count':len(records),
                   'new_candidates':len(result)-len(existing),'existing_candidate_references':reused,
                   'replacement_contract_available':sum(not r['annotation_replacement_blockers'] for r in records),
                   'replacement_blockers':dict(Counter(reason for r in records for reason in r['annotation_replacement_blockers'])),
                   'index_sha256':identity['index_sha256'],'cache_hit':hit,'cache_path':str(path),
                   'formal_acceptance_promoted':False,'elapsed_s':round(time.monotonic()-started,3)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index',type=Path,required=True)
    parser.add_argument('--role',required=True)
    parser.add_argument('--dimensions',type=float,nargs=3)
    parser.add_argument('--limit',type=int,default=20)
    parser.add_argument('--function-tag',action='append',default=[])
    parser.add_argument('--text')
    args=parser.parse_args()
    index=AnnotationIndex(args.index)
    print(json.dumps({'completed_count':index.count(),'candidates':index.search(args.role,args.dimensions,args.limit,
        function_tags=args.function_tag,text=args.text)},indent=2))


if __name__=='__main__':
    main()
