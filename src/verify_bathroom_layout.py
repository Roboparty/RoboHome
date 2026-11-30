"""Bounded pose-level bathroom probe. Does not assemble or qualify a 3D scene."""
import argparse
import copy
import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parent
CODE=ROOT/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0]=[str(CODE),str(CODE.parent)]
import bathroom_relations as bath
import joint_layout as joint
import residential_soft_layout as soft
from residential_profile import load_profile

def solve(plan,room,entities,enabled):
    cfg=soft.validate_config({'bathroom':load_profile()['group_layout']['bathroom'] if enabled else None})
    request={'search':{'grid_step_m':.4,'residential_soft_layout':cfg}}
    order=sorted(entities,key=lambda e:({'shower':0,'bathtub':0,'sink':1,'toilet':2}.get(bath.semantic(e),3),e['entity_id']))
    selected={};nodes=0;failures=Counter();start=time.monotonic();limit=start+8
    state=soft.RoomImprovement(cfg,room['room_id'])
    def recurse(i):
        nonlocal nodes
        now=time.monotonic()
        stop=state.stop_reason(now,nodes)
        if stop or now>=limit or nodes>=5000:
            state.reason=stop or ('probe_time_limit' if now>=limit else 'probe_node_limit');return
        if i==len(order):
            penalty=soft.room_penalty(selected,room['room_id'],plan,cfg,joint.bounds,joint.front_vector)
            state.consider(selected,{},penalty,now,nodes);return
        entity=order[i]
        deadline=min(limit,state.started+cfg['max_extra_seconds']) if state.started is not None else limit
        for pose in joint.positions(entity,entity,room,plan,selected,request,soft_deadline=deadline):
            if state.stop_reason(time.monotonic(),nodes) or time.monotonic()>=limit or nodes>=5000:break
            nodes+=1
            errors=joint.placement_errors(pose,selected,plan,[])
            if errors:
                failures.update(e['reason'] for e in errors);continue
            selected[entity['entity_id']]=pose
            recurse(i+1);selected.pop(entity['entity_id'])
    recurse(0)
    if state.baseline is not None:state.reason=state.reason or state.stop_reason(time.monotonic(),nodes)
    chosen=list((state.assignments or {}).values());wall=plan.get('wall_thickness_m',.2)/2
    x0,y0,x1,y1=room['bounds_m'];inner=[x0+wall,y0+wall,x1-wall,y1-wall]
    report=bath.evaluate(chosen,room['room_id'],plan,inner,joint.bounds,joint.front_vector,load_profile()['group_layout']['bathroom']) if chosen else None
    errors=[]
    for p in chosen:errors.extend(joint.placement_errors(p,{q['entity_id']:q for q in chosen if q['entity_id']!=p['entity_id']},plan,[]))
    return dict(enabled=enabled,feasible_pose_layout=bool(chosen),elapsed_seconds=round(time.monotonic()-start,4),
        nodes=nodes,complete_solutions=state.count,stop_reason=state.reason or 'domain_exhausted',
        rejection_counts=dict(failures),final_native_pose_errors=errors,report=report,
        entities=[dict(entity_id=e['entity_id'],asset_id=e['asset_id'],role=e['role'],room_id=e['room_id'],
            center_xy_m=e['center_xy_m'],yaw_deg=e['yaw_deg'],base_z_m=e['base_z_m'],dimensions_m=e['dimensions_m'],
            uniform_scale=e['uniform_scale'],bounds_m=joint.bounds(e),front=joint.front_vector(e)) for e in chosen])

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--manifest',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    args=p.parse_args();assert args.out.resolve()!=args.manifest.resolve()
    raw=args.manifest.read_bytes();manifest=json.loads(raw);source=manifest['floor_plan']
    room=next(r for r in source['rooms'] if r['room_type']=='bathroom');rid=room['room_id']
    actual=[copy.deepcopy(e) for e in manifest['entities'] if e.get('room_id')==rid]
    base=copy.deepcopy(source);base['rooms']=[room]
    cases=[('current_1.80x3.20',base,actual)]
    for width,height,side in [(1.6,2.4,'S'),(1.6,2.4,'E'),(1.8,2.6,'W'),(2.,2.,'N'),(2.4,2.8,'S')]:
        sample=dict(wall_thickness_m=.2,wall_height_m=2.8,rooms=[dict(room_id=rid,room_type='bathroom',bounds_m=[0,0,width+.2,height+.2])],windows=[])
        orientation='H' if side in ('S','N') else 'V';span=width if orientation=='H' else height
        line={'S':0,'N':height+.2,'W':0,'E':width+.2}[side]
        sample['doors']=[dict(door_id='test',room_ids=[rid,'hall'],wall_orientation=orientation,wall_line_m=line,door_interval_m=[span/2-.3,span/2+.5])]
        rows=copy.deepcopy(actual)
        for e in rows:e['center_xy_m']=[width/2+.1,height/2+.1]
        cases.append((f'compact_{width:.1f}x{height:.1f}_{side}',sample,rows))
    results=[]
    for name,plan,entities in cases:
        r=plan['rooms'][0];item=dict(name=name,room=r,doors=plan['doors'],windows=plan.get('windows',[]))
        item['off']=solve(plan,r,entities,False);item['on']=solve(plan,r,entities,True);results.append(item)
        print(json.dumps(dict(name=name,off={k:item['off'][k] for k in ('feasible_pose_layout','elapsed_seconds','nodes','complete_solutions')},on={k:item['on'][k] for k in ('feasible_pose_layout','elapsed_seconds','nodes','complete_solutions')})),flush=True)
    output=dict(schema='rhg.bathroom-pose-probe.v1',source_manifest_sha256=hashlib.sha256(raw).hexdigest(),
        implementation_sha256={name:hashlib.sha256((CODE/name).read_bytes()).hexdigest() for name in ('bathroom_relations.py','joint_layout.py','residential_soft_layout.py')},
        profile_sha256=hashlib.sha256((ROOT/'residential_rules.json').read_bytes()).hexdigest(),
        scope='Native positions and placement_errors on measured asset footprints. Synthetic compact rooms use same asset sizes. No asset admission, floor mesh support, saved mesh, door motion mesh or full-house passage qualification.',
        physical_qualification_claimed=False,saved_3d_scene_generated=False,cases=results)
    args.out.parent.mkdir(parents=True,exist_ok=True);args.out.write_text(json.dumps(output,ensure_ascii=False,indent=2,allow_nan=False)+'\n')

if __name__=='__main__':main()
