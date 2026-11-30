"""Source-bound sliding storage evidence and a narrow bedside access exception."""
import hashlib
import itertools
import json
import math
from pathlib import Path
from urllib.parse import unquote, urlparse


def _binding(candidate):
    return {k:candidate.get(k) for k in ('asset_id','asset_sha256','runtime_sha256','canonical_transform','canonical_front_axis')}


def _box(value):
    if not isinstance(value,list) or len(value)!=2 or any(len(p)!=3 for p in value):
        raise ValueError('Storage swept bounds require two xyz endpoints')
    if any(not math.isfinite(float(x)) for p in value for x in p) or any(value[0][i]>=value[1][i] for i in range(3)):
        raise ValueError('Invalid storage swept bounds')
    return value


def attach(candidate,evidence):
    result=dict(candidate);result.pop('storage_access_certificate',None)
    layout=(evidence or {}).get('source_functional_layout') or (evidence or {}).get('functional_layout') or candidate.get('source_functional_layout') or {}
    access=layout.get('storage_access')
    if not access:return result
    if access.get('mechanism')!='sliding':raise ValueError('Unsupported storage mechanism')
    observation=access.get('source_joint_observation') or {}
    uri=observation.get('uri') or access.get('observation_uri','');digest=observation.get('sha256') or access.get('observation_sha256');parsed=urlparse(uri)
    if parsed.scheme not in ('','file') or parsed.netloc:raise ValueError('Storage observation must be a local file')
    raw=Path(unquote(parsed.path)).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=digest:raise ValueError('Storage observation hash mismatch')
    obs=json.loads(raw)
    if obs.get('schema')!='rhg.usd-storage-mechanism.v1' or obs.get('complete_observation') is not True:
        raise ValueError('Incomplete storage mechanism observation')
    for source,target in [('asset_id','asset_id'),('source_sha256','asset_sha256'),('runtime_sha256','runtime_sha256'),('canonical_transform','canonical_transform'),('front_axis','canonical_front_axis')]:
        if obs.get(source) is None or obs.get(source)!=candidate.get(target):raise ValueError('Storage observation binding mismatch: '+source)
    # Observation axes and sweeps are USD world coordinates in version 1.
    # Nonidentity source transforms need an explicit frame conversion first.
    if candidate['canonical_transform']!=[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]:
        raise ValueError('Storage observation requires identity canonical transform')
    axis=obs['front_axis']
    if axis not in ('+X','-X','+Y','-Y'):raise ValueError('Unknown storage front')
    front=[1,0,0] if axis.endswith('X') else [0,1,0]
    doors=obs.get('sliding_doors');drawers=obs.get('drawers')
    if not isinstance(doors,list) or not doors or not isinstance(drawers,list) or obs.get('other_movable_joints')!=[]:
        raise ValueError('Unobserved or unknown storage mechanisms')
    sweeps=[]
    for is_door,rows in ((True,doors),(False,drawers)):
        for joint in rows:
            if not joint.get('joint_path') or not joint.get('body0') or not joint.get('body1') or joint.get('axis') not in ('X','Y','Z'):raise ValueError('Incomplete storage joint identity')
            if joint.get('type')!='PhysicsPrismaticJoint' or joint.get('enabled') is not True:raise ValueError('Storage joint is not an enabled prismatic joint')
            lo,hi=joint.get('lower_limit_m'),joint.get('upper_limit_m')
            if not all(isinstance(x,(int,float)) and math.isfinite(x) for x in (lo,hi)) or hi-lo<=.001:raise ValueError('Storage joint has invalid limits')
            motion=joint.get('world_motion_axis')
            if not isinstance(motion,list) or len(motion)!=3 or any(not isinstance(x,(float,int)) or not math.isfinite(x) for x in motion):raise ValueError('Storage motion axis missing')
            norm=math.sqrt(sum(x*x for x in motion))
            if abs(norm-1)>.001:raise ValueError('Storage motion axis not normalized')
            dot=abs(sum(a*b for a,b in zip(front,motion)))
            if is_door and (dot>.001 or abs(motion[2])>.001):raise ValueError('Door does not slide parallel to cabinet front')
            if not is_door:
                if dot<.999:raise ValueError('Unknown drawer motion direction')
                sweeps.append(_box(joint.get('swept_bounds_xyz_m')))
    result['storage_access_certificate']=dict(schema='rhg.storage-access-certificate.v1',binding=_binding(candidate),
        observation_uri=uri,observation_sha256=digest,mechanism='sliding',
        drawer_swept_bounds_xyz_m=sweeps,canonical_bounds_xyz_m=_box(obs.get('canonical_bounds_xyz_m')))
    return result


def _drawer_collision(wardrobe,nightstand,bounds):
    box=bounds(nightstand);z=nightstand.get('base_z_m',0);height=nightstand['dimensions_m'][2]
    angle=math.radians(wardrobe.get('yaw_deg',0));c,s=math.cos(angle),math.sin(angle)
    scale=wardrobe.get('uniform_scale',1);cx,cy=wardrobe['center_xy_m'];base=wardrobe.get('base_z_m',0)
    source_low,source_high=wardrobe['storage_access_certificate']['canonical_bounds_xyz_m']
    ox,oy=(source_low[0]+source_high[0])/2,(source_low[1]+source_high[1])/2
    oz=source_low[2]
    for low,high in wardrobe['storage_access_certificate']['drawer_swept_bounds_xyz_m']:
        points=[(cx+scale*(c*(x-ox)-s*(y-oy)),cy+scale*(s*(x-ox)+c*(y-oy)),base+scale*(t-oz)) for x,y,t in itertools.product(*zip(low,high))]
        a=[min(p[i] for p in points) for i in range(3)];b=[max(p[i] for p in points) for i in range(3)]
        if min(b[2],z+height)-max(a[2],z)>1e-5 and min(b[0],box[2])-max(a[0],box[0])>1e-5 and min(b[1],box[3])-max(a[1],box[1])>1e-5:return True
    return False


def corner_exception(wardrobe,nightstand,assigned,bounds,front):
    """Exempt only a functional-access proxy; callers retain entity collisions."""
    from bedroom_relations import role
    cert=wardrobe.get('storage_access_certificate') or {}
    if cert.get('schema')!='rhg.storage-access-certificate.v1' or cert.get('binding')!=_binding(wardrobe):return False
    if role(wardrobe)!='wardrobe' or wardrobe.get('room_id')!=nightstand.get('room_id'):return False
    explicit=(nightstand.get('category')=='nightstand' or nightstand.get('role')=='nightstand' or nightstand.get('furnishing_function')=='bedside_surface' or 'bedside' in str(nightstand.get('_layout_kind','')) or 'nightstand' in str(nightstand.get('layout_relation','')))
    if not explicit:return False
    beds=[p for p in assigned.values() if p.get('room_id')==wardrobe.get('room_id') and (p.get('role')=='bed' or p.get('category')=='bed')]
    if len(beds)!=1:return False
    bedfront=front(beds[0]);wf=front(wardrobe)
    if abs(bedfront[0])<.999 or abs(wf[1])<.999:return False
    inner=wardrobe.get('_inner')
    if not inner:return False
    w,n=bounds(wardrobe),bounds(nightstand)
    side=0 if bedfront[0]>0 else 2;wall=inner[side]
    if abs(w[side]-wall)>.035 or abs(n[side]-wall)>.035:return False
    back=3 if wf[1]<0 else 1
    if abs(w[back]-inner[back])>.035:return False
    width=w[2]-w[0];blocked=max(0,min(w[2],n[2])-max(w[0],n[0]))
    if width-blocked<.60-1e-6:return False
    return not _drawer_collision(wardrobe,nightstand,bounds)
