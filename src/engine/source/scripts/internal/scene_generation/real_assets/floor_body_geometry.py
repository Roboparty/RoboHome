"""Measured lower mesh faces for conservative, height-aware rug collision search."""
import hashlib
import json
import math
import os
import sqlite3
import tempfile
from pathlib import Path

from layout_surface_feedback import identity
from stage_checkpoint import HashMemo

_LOWER={}
_RUG_LAYERS={}
_INDEX_SCHEMA='rhg.floor_body_record_index.v1'


def _record_index_dir():
    explicit=os.environ.get('RHG_FLOOR_BODY_INDEX_CACHE')
    if explicit:return Path(explicit)
    for env_key in ('RHG_ATTRIBUTE_INDEX_CACHE','RHG_DIGEST_CACHE'):
        value=os.environ.get(env_key)
        if value:return Path(value).expanduser().resolve().parent/'floor_body_index'
    return None


def _indexed_source_records(source_path, source_sha, expected_schema, producer_sha, wanted_keys, cache_dir):
    """Query only wanted_keys from a hash-verified per-source SQLite record index."""
    import fcntl
    cache_dir=Path(cache_dir)
    cache_dir.mkdir(parents=True,exist_ok=True)
    cache_key=hashlib.sha256(f'{_INDEX_SCHEMA}:{expected_schema}:{source_sha}:{producer_sha}'.encode()).hexdigest()
    db_path=cache_dir/(cache_key+'.sqlite3')
    lock_path=cache_dir/(cache_key+'.lock')
    expected_meta=(_INDEX_SCHEMA,expected_schema,source_sha,producer_sha)

    def _query(db):
        row=db.execute('SELECT index_schema,data_schema,source_sha256,producer_sha256 FROM meta').fetchone()
        if row!=expected_meta:
            raise ValueError('floor_body_index_meta_mismatch')
        keys=sorted(wanted_keys)
        out={}
        for start in range(0,len(keys),500):
            chunk=keys[start:start+500]
            placeholders=','.join('?' for _ in chunk)
            for k,raw in db.execute(f'SELECT record_key,record_json FROM records WHERE record_key IN ({placeholders})',chunk):
                out[k]=json.loads(raw)
        return out

    if db_path.is_file():
        try:
            with sqlite3.connect(db_path.resolve().as_uri()+'?mode=ro',uri=True,timeout=30.0) as db:
                db.execute('PRAGMA query_only=ON')
                return _query(db)
        except (OSError,sqlite3.Error,ValueError,json.JSONDecodeError):
            pass

    with lock_path.open('a+b') as lock_stream:
        fcntl.flock(lock_stream.fileno(),fcntl.LOCK_EX)
        try:
            if db_path.is_file():
                try:
                    with sqlite3.connect(db_path.resolve().as_uri()+'?mode=ro',uri=True,timeout=30.0) as db:
                        db.execute('PRAGMA query_only=ON')
                        return _query(db)
                except (OSError,sqlite3.Error,ValueError,json.JSONDecodeError):
                    pass
            data=json.loads(Path(source_path).read_text())
            if data.get('schema')!=expected_schema or data.get('producer_sha256')!=producer_sha:
                raise ValueError('Floor body geometry requires current source preparation'
                                 if expected_schema=='rhg.floor_body_meshes.v1'
                                 else 'Support obstacles require current source preparation')
            fd,tmp_name=tempfile.mkstemp(dir=cache_dir,prefix=cache_key+'.',suffix='.tmp')
            os.close(fd)
            tmp_path=Path(tmp_name)
            try:
                with sqlite3.connect(str(tmp_path)) as db:
                    db.execute('PRAGMA synchronous=OFF')
                    db.execute('PRAGMA journal_mode=OFF')
                    db.execute('CREATE TABLE meta(index_schema TEXT,data_schema TEXT,source_sha256 TEXT,producer_sha256 TEXT)')
                    db.execute('INSERT INTO meta VALUES(?,?,?,?)',expected_meta)
                    db.execute('CREATE TABLE records(record_key TEXT PRIMARY KEY,record_json TEXT NOT NULL)')
                    db.executemany(
                        'INSERT INTO records VALUES(?,?)',
                        ((k,json.dumps(v,separators=(',',':'))) for k,v in data['records'].items()),
                    )
                os.replace(tmp_path,db_path)
            finally:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
            return {k:data['records'][k] for k in wanted_keys if k in data['records']}
        finally:
            fcntl.flock(lock_stream.fileno(),fcntl.LOCK_UN)


def has_support_obstacles(reference):
    if not reference:return False
    path=Path(reference['path'])
    if not path.is_file():return False
    index=json.loads(path.read_text())
    return (index.get('schema') in ('rhg.floor_body_mesh_index.v2','rhg.floor_body_mesh_index.v3')
            and bool(index.get('support_obstacle_sources')))


def load(reference, parsed_cache=None, wanted_keys=None):
    # Cache parsing only; every reference still passes through HashMemo.
    if not reference:return {}
    memo=HashMemo();path=Path(reference['path'])
    if memo.digest(path)!=reference['sha256']:raise ValueError('Floor body index changed')
    def parsed(path, digest):
        path=Path(path)
        if parsed_cache is None:
            return json.loads(path.read_text())
        key=(str(path),digest)
        if key not in parsed_cache:
            parsed_cache[key]=json.loads(path.read_text())
        return parsed_cache[key]
    index=parsed(path,reference['sha256'])
    if index.get('schema') not in ('rhg.floor_body_mesh_index.v1','rhg.floor_body_mesh_index.v2','rhg.floor_body_mesh_index.v3'):raise ValueError('Unsupported floor body index')
    cache_dir=_record_index_dir() if wanted_keys is not None else None
    wanted=set(wanted_keys) if wanted_keys is not None else None
    records={};producer=memo.digest(Path(__file__).with_name('probe_floor_body_geometry.py'))
    for source in index['sources']:
        if memo.digest(source['path'])!=source['sha256']:raise ValueError('Floor body evidence changed')
        matched=None
        if cache_dir is not None:
            try:
                matched=_indexed_source_records(
                    source['path'],source['sha256'],'rhg.floor_body_meshes.v1',producer,wanted,cache_dir)
            except (OSError,sqlite3.Error):
                matched=None
        if matched is None:
            data=parsed(source['path'],source['sha256'])
            if data.get('schema')!='rhg.floor_body_meshes.v1' or data.get('producer_sha256')!=producer:
                raise ValueError('Floor body geometry requires current source preparation')
            matched=(data['records'] if wanted is None
                     else {k:data['records'][k] for k in wanted if k in data['records']})
        for key,row in matched.items():
            if key in records and records[key]['identity']!=row['identity']:raise ValueError('Conflicting floor geometry')
            records[key]=dict(row,evidence_path=source['path'],evidence_sha256=source['sha256'],record_id=key)
    if index['schema'] in ('rhg.floor_body_mesh_index.v2','rhg.floor_body_mesh_index.v3'):
        if not index.get('support_obstacle_sources'):raise ValueError('Missing required support obstacle sources')
        producer=memo.digest(Path(__file__).with_name('probe_support_obstacles.py'))
        for source in index['support_obstacle_sources']:
            if memo.digest(source['path'])!=source['sha256']:raise ValueError('Support obstacle evidence changed')
            matched=None
            if cache_dir is not None:
                try:
                    matched=_indexed_source_records(
                        source['path'],source['sha256'],'rhg.support_obstacle_projections.v1',producer,wanted,cache_dir)
                except (OSError,sqlite3.Error):
                    matched=None
            if matched is None:
                data=parsed(source['path'],source['sha256'])
                if data.get('schema')!='rhg.support_obstacle_projections.v1' or data.get('producer_sha256')!=producer:
                    raise ValueError('Support obstacles require current source preparation')
                matched=(data['records'] if wanted is None
                         else {k:data['records'][k] for k in wanted if k in data['records']})
            for key,row in matched.items():
                entry=records.setdefault(key,{'identity':row['identity']})
                if entry['identity']!=row['identity']:raise ValueError('Support obstacle source identity differs')
                entry['_support_obstacles']=dict(row,evidence_path=source['path'],evidence_sha256=source['sha256'],record_id=key)
    return records


load._supports_wanted_keys=True


def attach(candidate,records):
    row=records.get(candidate.get('pool_candidate_key'))
    if row is None:return candidate
    if row['identity']!=identity(candidate):raise ValueError('Floor body source identity differs')
    result=dict(candidate)
    if 'triangles_xyz_m' in row:result['_floor_body_geometry']=row
    if '_support_obstacles' in row:result['_support_obstacles']=row['_support_obstacles']
    return result


def layers(row):
    from shapely.geometry import MultiPoint
    from shapely.ops import unary_union
    from shapely.prepared import prep
    key=(row['evidence_sha256'],json.dumps(row['identity'],sort_keys=True))
    if key not in _RUG_LAYERS:
        groups={}
        for triangle in row['triangles_xyz_m']:
            height=max(p[2] for p in triangle)
            if height<=.005001:continue
            polygon=MultiPoint([(p[0],p[1]) for p in triangle]).convex_hull
            if polygon.is_empty:continue
            bucket=int(math.ceil(height/.001))
            group=groups.setdefault(bucket,{'height':height,'faces':[]})
            group['height']=max(group['height'],height);group['faces'].append(polygon)
        _RUG_LAYERS[key]=[(g['height'],prep(unary_union(g['faces']))) for _,g in sorted(groups.items())]
    return _RUG_LAYERS[key]


def lower_projection(row,height):
    from shapely.geometry import MultiPoint
    from shapely.ops import unary_union
    from probe_floor_body_geometry import clip_below
    key=(row['evidence_sha256'],row['record_id'],round(height,8))
    if key not in _LOWER:
        faces=[]
        for triangle in row['triangles_xyz_m']:
            if min(p[2] for p in triangle)>=height:continue
            points=clip_below(triangle,height)
            if points:
                # Each clipped native triangle is convex. Preserve vertical
                # faces as lines; never fill a hull between separate chair legs.
                face=MultiPoint([(p[0],p[1]) for p in points]).convex_hull
                if not face.is_empty:faces.append(face)
        _LOWER[key]=unary_union(faces)
    return _LOWER[key]


def collision(rug,furniture,required=False):
    from source_support import transform_polygon,rectangle
    from shapely.affinity import affine_transform
    def box(e):
        points=transform_polygon(e['source_visual_footprint_polygon_xy_m'],e) if e.get('source_visual_footprint_polygon_xy_m') else rectangle(e)
        return [min(p[i] for p in points) for i in (0,1)]+[max(p[i] for p in points) for i in (0,1)]
    a,b=box(rug),box(furniture)
    if min(a[2],b[2])<=max(a[0],b[0]) or min(a[3],b[3])<=max(a[1],b[1]):return None
    surface=rug.get('_floor_body_geometry')
    if surface is None:
        if required:return {'reason':'full_floor_cover_mesh_unknown','entity_id':rug['entity_id']}
        surface=rug.get('_surface_feedback')
    if not surface:return {'reason':'floor_cover_surface_unknown','entity_id':rug['entity_id']}
    if surface.get('band_height_m',float('inf'))<rug['dimensions_m'][2]+.002:
        return {'reason':'full_floor_cover_mesh_band_too_short','entity_id':rug['entity_id']}
    bands=layers(surface)
    if not bands:return None
    rug_base=rug.get('base_z_m',0);body_base=furniture.get('base_z_m',0)
    depths=[min(a[i+2],b[i+2])-max(a[i],b[i]) for i in (0,1)]
    depths.append(min(rug_base+rug['dimensions_m'][2],body_base+furniture['dimensions_m'][2])-max(rug_base,body_base))
    if min(depths)<=.005001:return None
    parent=furniture.get('supported_by_entity_id') or furniture.get('support_entity_id')
    contact_authorized=parent==rug['entity_id'] or body_base<=.005001
    allowed_top=body_base+.005001 if contact_authorized else body_base
    maximum=bands[-1][0]+rug_base-body_base
    if maximum<=1e-6:return None
    body=furniture.get('_floor_body_geometry')
    if not body:
        return {'reason':'floor_body_mesh_unknown','entity_id':furniture['entity_id']} if required else None
    if maximum>body['band_height_m']:
        return {'reason':'floor_body_band_too_short','entity_id':furniture['entity_id'],'required_height_m':maximum}
    angle=math.radians(furniture['yaw_deg']-rug['yaw_deg']);c,s=math.cos(angle),math.sin(angle)
    yaw=math.radians(-rug['yaw_deg']);rc,rs=math.cos(yaw),math.sin(yaw)
    dx=furniture['center_xy_m'][0]-rug['center_xy_m'][0];dy=furniture['center_xy_m'][1]-rug['center_xy_m'][1]
    transform=[c,-s,s,c,rc*dx-rs*dy,rs*dx+rc*dy]
    furniture['floor_body_geometry_evidence']={k:body[k] for k in ('identity','evidence_path','evidence_sha256','band_height_m','record_id')}
    for height,region in bands:
        if height+rug_base<=allowed_top:continue
        # The gate tolerates intersections near the common contact PLANE.
        # It does not permit 5mm penetration into every higher rug fold.
        cutoff=height+rug_base-body_base
        if cutoff<=1e-6:continue
        lower=lower_projection(body,cutoff)
        if region.intersects(affine_transform(lower,transform)):
            from source_mesh_contacts import forbidden_contact
            witness=forbidden_contact(surface,body,transform,body_base-rug_base,
                                      allowed_top-rug_base if contact_authorized else None)
            if witness is None:return None
            return {'reason':'floor_cover_mesh_intersection','entity_id':furniture['entity_id'],'rug':rug['entity_id'],
                'body_evidence_sha256':body['evidence_sha256'],'rug_evidence_sha256':surface['evidence_sha256'],
                'height_layer_top_m':height,'contact_tolerance_m':.005,
                'method':'native_lower_faces_against_complete_rug_mesh_layers_above_contact_band',
                'source_triangle_witness':witness,
                'planning_conservatism':'height-layer broad phase followed by native triangle intersections; saved mesh gate unchanged'}
    furniture['floor_body_geometry_evidence']={k:body[k] for k in ('identity','evidence_path','evidence_sha256','band_height_m','record_id')}
    return None
