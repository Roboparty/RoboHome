"""Read-only manifest evidence and explicitly soft residential measurements."""
import argparse
import hashlib
import json
import math
import os
from collections import Counter
from pathlib import Path
from shapely.geometry import box
from shapely.ops import unary_union
from layout_conventions_audit import footprint, front_of
from residential_profile import load_profile
from task_scene_setup import ROOM_MAP


def loss(value, ideal, endpoints):
    lo,hi=ideal
    if lo<=value<=hi:return 0.
    if value<lo:return min(1.,(lo-value)/(lo-endpoints[0])) if lo>endpoints[0] else 1.
    return min(1.,(value-hi)/(endpoints[1]-hi))


def safe_front(e):
    v=e.get("world_front_vector_xy", e.get("applied_world_front_vector_xy"))
    if not isinstance(v,(list,tuple)) or len(v)!=2:return None
    if any(not isinstance(x,(int,float)) or not math.isfinite(x) for x in v):return None
    return front_of(e)


def polygon(e):
    if e.get("_conflicting_duplicate"):return None
    try:
        for key in ('dimensions_m','center_xy_m'):
            if not all(math.isfinite(float(v)) for v in e[key]):return None
        if min(e['dimensions_m'][:2])<=0 or not math.isfinite(float(e.get('yaw_deg',0))):return None
        p=footprint(e)
        return p if p.is_valid and p.area>0 and all(math.isfinite(v) for v in p.bounds) else None
    except (KeyError,TypeError,ValueError,IndexError):return None


def evaluate(manifest,spec,profile=None):
    profile=profile or load_profile(); cfg=profile['scoring']
    entities=manifest.get('entities',[]); counts=Counter(e.get('entity_id') for e in entities)
    duplicates=sorted(str(k) for k,v in counts.items() if v>1)
    actual={}
    for e in entities:
        key=e.get('entity_id')
        if key not in actual:actual[key]=dict(e)
        elif actual[key]!=e:actual[key]['_conflicting_duplicate']=True
    entities=list(actual.values())
    claimed=set(); fulfilled=set(); rows=[]
    program=spec.get('constraints',{}).get('furnishing',{}).get('quantity_program')
    gaps=(program or {}).get('coverage_gaps',[])
    for r in (program or {}).get('requirements',[]):
        ids=list(dict.fromkeys(r.get('entity_ids',[]))); target=r.get('target_count',r.get('required_count',1))
        present=[i for i in ids if i in actual and not actual[i].get('_conflicting_duplicate') and i not in claimed and ROOM_MAP.get(actual[i].get('room_id'),actual[i].get('room_id'))==ROOM_MAP.get(r['room_id'],r['room_id'])][:target]
        claimed.update(ids); fulfilled.update(present)
        rows.append(dict(room_id=r['room_id'],function=r.get('function'),target_count=target,fulfilled_count=len(present),missing_count=max(0,target-len(present)),missing_entity_ids=[i for i in ids if i not in present]))
    denominator=sum(r['target_count'] for r in rows)+sum(g.get('missing_count',1) for g in gaps)
    completion=dict(score=100*len(fulfilled)/denominator if denominator and program else None,rows=rows,coverage_gaps=gaps,desired_count=denominator,fulfilled_count=len(fulfilled),duplicate_actual_ids=duplicates,all_quantities_fulfilled=bool(denominator and len(fulfilled)==denominator and not duplicates),evidence='saved manifest presence only; not native geometry qualification',evidence_kind='inventory_presence',retained_extra_entity_ids=sorted(str(i) for i in actual if i not in claimed))
    measurements=[]; per_room=[]; area=0.
    def add(room,metric,value=None,penalty=None,status=None,ids=None):
        measurements.append(dict(room_id=room,metric=metric,value=value,loss=penalty,status=status or ('measured' if value is not None else 'unknown'),entity_ids=ids or []))
    plan=manifest.get('floor_plan',{})
    for room in plan.get('rooms',[]):
        rid=room['room_id']; es=[e for e in entities if ROOM_MAP.get(e.get('room_id'),e.get('room_id'))==rid]
        typ=room.get('room_type',''); typ='bedroom' if 'bedroom' in typ else typ
        start=len(measurements)
        try:
            x0,y0,x1,y1=room['bounds_m']; inset=plan.get('wall_thickness_m',.2)/2
            if not all(math.isfinite(v) for v in (x0,y0,x1,y1,inset)) or x1-x0<=2*inset or y1-y0<=2*inset:raise ValueError()
            area+=(x1-x0)*(y1-y0); inner=box(x0+inset,y0+inset,x1-inset,y1-inset)
            floor=[]
            for e in es:
                if e.get('role') in ('rug','carpet','plant','lamp') or e.get('support_entity_id') or e.get('supported_by') or e.get('supported_by_entity_id'):continue
                z=e.get('base_z_m',e.get('base_z',0))
                if not math.isfinite(float(z)):raise ValueError()
                if z>.05:continue
                p=polygon(e)
                if p is None:raise ValueError()
                floor.append(p)
            value=unary_union(floor).intersection(inner).area/inner.area
            ideal=cfg['occupancy'].get(typ)
            add(rid,'occupancy',value,loss(value,ideal,[0,min(1,ideal[1]+cfg['occupancy_upper_margin'])]) if ideal else None,status='measured' if ideal else 'not_applicable')
        except (KeyError,ValueError,TypeError):add(rid,'occupancy')
        bedside={i for r in (program or {}).get('requirements',[]) if r.get('function')=='bedside_surface' for i in r.get('entity_ids',[])}
        for metric,source,target in [('sofa_coffee_gap','sofa','coffee_table'),('bed_nightstand_gap','bed','nightstand'),('sofa_tv_angle','sofa','television')]:
            src=[e for e in es if e.get('role')==source]; dst=[e for e in es if e.get('role')==target or target=='nightstand' and e.get('entity_id') in bedside]
            if not src or not dst:
                expected=any(ROOM_MAP.get(r.get('room_id'),r.get('room_id'))==rid and r.get('function') in {'sofa_coffee_gap':['main_seating','task_surface'],'bed_nightstand_gap':['sleeping','bedside_surface'],'sofa_tv_angle':['main_seating','media_display']}[metric] for r in (program or {}).get('requirements',[]))
                add(rid,metric,status='unknown' if expected else 'not_applicable');continue
            for anchor in (dst if metric=='bed_nightstand_gap' else src):
                a=anchor
                targets=src if metric=='bed_nightstand_gap' else dst
                if metric=='bed_nightstand_gap':
                    explicit=[a.get(k) for k in ('front_target_entity_id','support_entity_id','supported_by_entity_id','supported_by')]
                    associated=[b for b in src if b.get('entity_id') in explicit]
                    if associated:targets=associated
                pa=polygon(a); candidates=[(polygon(b),b) for b in targets]
                if pa is None or any(p is None for p,b in candidates):add(rid,metric);continue
                pb,b=min(candidates,key=lambda item:(pa.distance(item[0]),str(item[1].get('entity_id'))))
                value=pa.distance(pb)
                if metric=='bed_nightstand_gap':a,b=b,a
                if metric=='sofa_tv_angle':
                    f=safe_front(a); dx=pb.centroid.x-pa.centroid.x; dy=pb.centroid.y-pa.centroid.y; norm=math.hypot(dx,dy)
                    if not f or not norm or not all(math.isfinite(v) for v in f):add(rid,metric);continue
                    value=math.degrees(math.acos(max(-1,min(1,(f[0]*dx+f[1]*dy)/norm))))
                    ideal=[0,cfg[metric]]; ends=[0,cfg['sofa_tv_penalty_angle']]
                else:
                    ideal=cfg[metric];ends=cfg['sofa_coffee_penalty_endpoints'] if metric=='sofa_coffee_gap' else [0,cfg['bed_nightstand_penalty_high']]
                add(rid,metric,value,loss(value,ideal,ends),ids=[a.get('entity_id'),b.get('entity_id')])
        per_room.append(dict(room_id=rid,entity_count=len(es),measurements=measurements[start:]))
    measured=[r['loss'] for r in measurements if r['loss'] is not None]; expected=sum(r['status']!='not_applicable' for r in measurements)
    from residential_use_quality import evaluate_group_use
    group_use=evaluate_group_use(manifest,spec,profile.get('use_quality'))
    legacy_score=100*(1-sum(measured)/len(measured)) if measured else None
    legacy_coverage=dict(measured=len(measured),expected=expected,ratio=len(measured)/expected if expected else None)
    return dict(group_use=group_use,group_use_score=group_use['score'],group_use_coverage=group_use['coverage'],legacy_soft_layout=dict(score=legacy_score,coverage=legacy_coverage,scope='legacy occupancy and sofa/bed pair proxies only; not whole-house functional coverage'),schema='rhg.residential-quality.v1',units=dict(distance='meters',angle='degrees',occupancy='ratio'),room_bounds_sum_area_m2=area,area_definition='sum of room bounds rectangles; not gross or saleable area',entity_count=len(entities),per_room=per_room,function_completion=completion,soft_layout_score=100*(1-sum(measured)/len(measured)) if measured else None,measurement_coverage=dict(measured=len(measured),expected=expected,ratio=len(measured)/expected if expected else None),profile_sha256=profile.get('config_sha256'))


def main():
    p=argparse.ArgumentParser()
    for name in ('manifest','spec','out'):p.add_argument('--'+name,required=True)
    p.add_argument('--shell');p.add_argument('--profile',default='balanced_visual_v1');a=p.parse_args()
    out=Path(a.out)
    for source in (a.manifest,a.spec,a.shell):
        if source and (out.resolve()==Path(source).resolve() or (out.exists() and os.path.samefile(out,source))):
            p.error('--out must differ from every input')
    report=evaluate(json.loads(Path(a.manifest).read_text()),json.loads(Path(a.spec).read_text()),load_profile(a.profile))
    report['inputs']={k:dict(path=str(Path(v).resolve()),sha256=hashlib.sha256(Path(v).read_bytes()).hexdigest()) for k,v in [('manifest',a.manifest),('spec',a.spec),('shell',a.shell)] if v}
    Path(a.out).write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')

if __name__=='__main__':main()
