"""Bounded, conservative rectangular kitchen completion (metres)."""
import copy
import math
import time


def overlap(a,b):
    return all(min(a[1][i],b[1][i])-max(a[0][i],b[0][i])>.005 for i in range(3))


def plan_completion(manifest, catalog, config=None):
    start=time.monotonic()
    cfg=dict(max_layouts=24,max_floor_modules=6,max_upper_cabinets=4,max_props=2,max_seconds=3.)
    cfg.update(config or {})
    for k,v in cfg.items():
        if not isinstance(v,(int,float)) or not math.isfinite(v) or v<=0 or (k!='max_seconds' and int(v)!=v):raise ValueError('Budgets must be finite and positive; counts integral')
    fp=manifest['floor_plan']; rooms=[r for r in fp['rooms'] if r.get('room_type')=='kitchen']
    if len(rooms)!=1:raise ValueError('Exactly one kitchen required')
    room=rooms[0]; rid=room['room_id']; bounds=room['bounds_m']; inset=fp.get('wall_thickness_m',.2)/2+.005
    lo=[bounds[0]+inset,bounds[1]+inset,0]; hi=[bounds[2]-inset,bounds[3]-inset,fp.get('wall_height_m',3.)]
    original=copy.deepcopy([e for e in manifest['entities'] if e.get('room_id')==rid]); omissions=[]; valid=[]
    def expired():return time.monotonic()-start>=cfg['max_seconds']
    for c in catalog:
        if expired():break
        d=c.get('dimensions_m',[])
        if c.get('reviewed_installation') not in ('floor','wall','surface') or c.get('canonical_front_axis')!='-Y' or not isinstance(d,(list,tuple)) or len(d)!=3 or any(not isinstance(x,(int,float)) or not math.isfinite(x) or x<=0 for x in d):
            omissions.append({'asset_id':c.get('asset_id'),'reason':'Unknown or malformed installation, canonical front, or dimensions'});continue
        expected={'kitchen_counter':'floor','upper_cabinet':'wall','range_hood':'wall'}.get(c.get('category'))
        gap=c.get('mounting_gap_m',.75)
        if (expected and c['reviewed_installation']!=expected) or not isinstance(gap,(int,float)) or not math.isfinite(gap) or gap<0:
            omissions.append({'asset_id':c.get('asset_id'),'reason':'Contradictory installation or malformed mounting gap'});continue
        valid.append(c)
    barriers=[]
    for o in fp.get('topology_adjacencies',[])+fp.get('windows',[])+fp.get('doors',[]):
        if o.get('room_id',rid)!=rid or (o.get('room_ids') and rid not in o['room_ids']):continue
        interval=o.get('door_interval_m') or (o.get('open_interval_m') if o.get('open_connection') else None) or o.get('window_interval_m') or o.get('interval_m')
        if not interval or 'wall_line_m' not in o:continue
        axis=1 if o.get('wall_orientation')=='H' else 0; tangent=1-axis; line=o['wall_line_m']; access='door_interval_m' in o or 'open_interval_m' in o
        b=[[0,0,o.get('sill_height_m',0)],[0,0,o.get('head_height_m',2.4)]]
        b[0][tangent],b[1][tangent]=interval;b[0][axis]=line-(.9+fp.get('wall_thickness_m',.2)/2 if access else inset+.8);b[1][axis]=line+(.9+fp.get('wall_thickness_m',.2)/2 if access else inset+.8);barriers.append(b)
    target=min(1.8,(hi[0]-lo[0])*(hi[1]-lo[1])*.15)
    def operation(e):
        b=copy.deepcopy(e['world_bbox_m']);f=e.get('world_front_vector_xy')
        if not f or max(abs(v) for v in f)<.9:return None
        a=0 if abs(f[0])>.5 else 1
        b[0][2]=0;b[1][2]=1.2
        if f[a]>0:b[0][a]=b[1][a];b[1][a]+=.9
        else:b[1][a]=b[0][a];b[0][a]-=.9
        return b
    def legal(box,existing,added,floor=False,front=None):
        if any(box[0][i]<lo[i]-1e-6 or box[1][i]>hi[i]+1e-6 for i in range(3)):return False
        if any(overlap(box,e['world_bbox_m']) for e in existing+added) or any(overlap(box,b) for b in barriers):return False
        if any(overlap(box,strip) for e in existing+added if e.get('category') in ('kitchen_counter','kitchen_sink','cooktop','stove','range','refrigerator') for strip in [operation(e)] if strip):return False
        if floor:
            a=0 if abs(front[0])>.5 else 1; strip=copy.deepcopy(box)
            if front[a]>0:strip[0][a]=box[1][a];strip[1][a]+=.9
            else:strip[1][a]=box[0][a];strip[0][a]-=.9
            if any(strip[0][i]<lo[i] or strip[1][i]>hi[i] for i in (0,1)):return False
            if any(overlap(strip,e['world_bbox_m']) for e in existing+added):return False
        return True
    def entity(c,box,yaw):
        e=copy.deepcopy(c);e.update(entity_id='completion__%03d'% (len(added)+1),room_id=rid,world_bbox_m=box,center_xy_m=[(box[0][i]+box[1][i])/2 for i in (0,1)],base_z_m=box[0][2],yaw_deg=yaw,world_front_vector_xy=[round(math.sin(math.radians(yaw))),round(-math.cos(math.radians(yaw)))],unit_scale=1.0);return e
    best=None; evaluated=0
    for variant in range(24):
        shift=[0,.3,.15,.45,-.15,-.3][variant%6]
        fridge_choice=variant//6
        if evaluated>=cfg['max_layouts'] or time.monotonic()-start>=cfg['max_seconds']:break
        existing=copy.deepcopy(original); counters=[e for e in existing if e.get('category')=='kitchen_counter']; ranges=[e for e in existing if e.get('category') in ('cooktop','stove','range')]
        if shift and counters:
            f=counters[0].get('world_front_vector_xy',[0,1]);t=0 if abs(f[1])>.5 else 1
            for e in existing:
                if e.get('category') in ('kitchen_counter','kitchen_sink','cooktop','stove','range'):
                    e['center_xy_m'][t]+=shift
                    for p in e['world_bbox_m']:p[t]+=shift
            if any(any(e['world_bbox_m'][0][i]<lo[i]-.005 or e['world_bbox_m'][1][i]>hi[i]+.005 for i in (0,1)) for e in existing):continue
        fridges=[e for e in existing if e.get('category')=='refrigerator']
        if fridge_choice and fridges:
            fridge=fridges[0]; old=copy.deepcopy(fridge); box=old['world_bbox_m']; center=old['center_xy_m']; yaw=old.get('yaw_deg',0)
            desired=(fridge_choice*90)%360; angle=math.radians(desired-yaw); co=round(math.cos(angle)); si=round(math.sin(angle))
            corners=[(center[0]+co*(x-center[0])-si*(y-center[1]),center[1]+si*(x-center[0])+co*(y-center[1])) for x in (box[0][0],box[1][0]) for y in (box[0][1],box[1][1])]
            rb=[[min(v[i] for v in corners) for i in (0,1)]+[box[0][2]],[max(v[i] for v in corners) for i in (0,1)]+[box[1][2]]]
            f=[round(math.sin(math.radians(desired))),round(-math.cos(math.radians(desired)))];a=0 if f[0] else 1;t=1-a
            destination=[0,0];destination[a]=lo[a] if f[a]>0 else hi[a]-(rb[1][a]-rb[0][a]);destination[t]=hi[t]-(rb[1][t]-rb[0][t])
            delta=[destination[i]-rb[0][i] for i in (0,1)]
            fridge.update(world_bbox_m=[[v[i]+delta[i] if i<2 else v[i] for i in range(3)] for v in rb],center_xy_m=[center[i]+delta[i] for i in (0,1)],yaw_deg=desired,world_front_vector_xy=f)
            if not legal(fridge['world_bbox_m'],[e for e in existing if e is not fridge],[],True,f):continue
        if shift:
            moved=[e for e in existing if e.get('category') in ('kitchen_counter','kitchen_sink','cooktop','stove','range')]
            others=[e for e in existing if e not in moved]
            if any(not legal(e['world_bbox_m'],others,[],True,e.get('world_front_vector_xy',[0,1])) for e in moved):continue
        added=[];run_counts={};length=0;counts={'kitchen_counter':0,'upper_cabinet':0,'range_hood':0}
        for category in ('range_hood','kitchen_counter','upper_cabinet'):
            supports=[]
            if category=='upper_cabinet':
                for source in counters+[e for e in added if e.get('category')=='kitchen_counter']:
                    source=copy.deepcopy(source);f=source.get('world_front_vector_xy',[0,1]);a=0 if abs(f[0])>.5 else 1;t=1-a;b=source['world_bbox_m']
                    merged=False
                    for run in supports:
                        rb=run['world_bbox_m']
                        if run.get('world_front_vector_xy')==f and abs(rb[1][2]-b[1][2])<=.05 and abs(rb[0][a]-b[0][a])<.05 and max(rb[0][t],b[0][t])-min(rb[1][t],b[1][t])<=.005:
                            rb[0][t]=min(rb[0][t],b[0][t]);rb[1][t]=max(rb[1][t],b[1][t]);merged=True;break
                    if not merged:supports.append(source)
            for c in [c for c in valid if c.get('category')==category]:
                for anchor in (ranges if category=='range_hood' else counters+fridges if category=='kitchen_counter' else supports):
                    if time.monotonic()-start>=cfg['max_seconds']:break
                    run_id=anchor.get('supporting_run_id',anchor['entity_id'])
                    f=anchor.get('world_front_vector_xy',[0,1]);a=0 if abs(f[0])>.5 else 1;t=1-a;b=anchor['world_bbox_m'];w,d,h=c['dimensions_m'];yaw=round(anchor.get('yaw_deg',0)/90)*90
                    if category=='range_hood':positions=[(b[0][t]+b[1][t]-w)/2];z=b[1][2]+c.get('mounting_gap_m',.75)
                    elif category=='upper_cabinet':
                        if w>b[1][t]-b[0][t]+.005 or run_counts.get(run_id,0)>=2:continue
                        span=b[1][t]-b[0][t]
                        row_start=(b[0][t]+b[1][t]-(2*w+.003))/2
                        positions=[row_start,row_start+w+.003] if span>=2*w+.003 else [(b[0][t]+b[1][t]-w)/2]
                        positions+= [b[0][t],b[1][t]-w]
                        z=b[1][2]+.55
                    else:positions=(p for n in range(1,min(64,int(cfg['max_floor_modules']))+1) for p in (b[0][t]-n*(w+.003),b[1][t]+.003+(n-1)*(w+.003)));z=0
                    for p in positions:
                        if expired() or (category=='upper_cabinet' and run_counts.get(run_id,0)>=2):break
                        limit=1 if category=='range_hood' else cfg['max_floor_modules'] if category=='kitchen_counter' else cfg['max_upper_cabinets']
                        if counts[category]>=limit or (category=='kitchen_counter' and length>=target):break
                        if category=='kitchen_counter' and anchor.get('category')!='refrigerator' and abs(h-b[1][2])>.05:continue
                        if category=='upper_cabinet':
                            peers=[e for e in added if e.get('category')=='upper_cabinet' and e.get('supporting_run_id')==run_id]
                            if peers and not any(abs(p-e['world_bbox_m'][1][t]-.003)<1e-6 or abs(p+w+.003-e['world_bbox_m'][0][t])<1e-6 for e in peers):continue
                        box=[[0,0,z],[0,0,z+h]];box[0][t]=p;box[1][t]=p+w
                        rear=lo[a] if f[a]>0 else hi[a];box[0][a]=rear if f[a]>0 else rear-d;box[1][a]=rear+d if f[a]>0 else rear
                        if legal(box,existing,added,category=='kitchen_counter',f):
                            e=entity(c,box,yaw);e['supporting_run_id']=run_id;e['supporting_entity_id']=anchor['entity_id'];added.append(e);counts[category]+=1;length+=w if category=='kitchen_counter' else 0
                            if category=='upper_cabinet':run_counts[run_id]=run_counts.get(run_id,0)+1
        landing=[]
        for fridge in fridges:
            fb=fridge['world_bbox_m'];f=fridge['world_front_vector_xy'];a=0 if abs(f[0])>.5 else 1;t=1-a
            for e in counters+[e for e in added if e.get('category')=='kitchen_counter']:
                eb=e['world_bbox_m'];ef=e.get('world_front_vector_xy',[0,0])
                if sum(f[i]*ef[i] for i in (0,1))>.99 and min(fb[1][a],eb[1][a])>max(fb[0][a],eb[0][a]):landing.append(max(0,fb[0][t]-eb[1][t],eb[0][t]-fb[1][t]))
        distance=min(landing) if landing else None
        evaluated+=1;score=(counts['range_hood'],counts['upper_cabinet'],distance is not None and distance<=.6,min(length,target),-abs(shift)-fridge_choice*.01)
        if best is None or score>best[0]:best=(score,existing,added,counts,length,distance)
    if best is None:best=((),original,[],{},0,None)
    _,existing,added,counts,length,distance=best
    for c in valid:
        if not any(e['asset_id']==c['asset_id'] for e in added):omissions.append({'asset_id':c['asset_id'],'reason':'No supported collision-free placement within bounded search'})
    return dict(existing_entities=existing,added_entities=added,omissions=omissions,alternatives_evaluated=evaluated,elapsed_seconds=time.monotonic()-start,stopping_cause='time_budget' if time.monotonic()-start>=cfg['max_seconds'] else 'max_layouts' if evaluated>=cfg['max_layouts'] else 'bounded_candidates_exhausted',unit_scale=1.0,metrics=dict(new_function_counts=counts,added_counter_length_m=length,target_counter_length_m=target,closest_fridge_landing_distance_m=distance,static_aisle_proxy_m=.9 if counts.get('kitchen_counter',0) else None,unresolved_states=['Rectangular static checks do not certify mesh physics or door swing','Separate wall runs do not establish corner continuity']))
