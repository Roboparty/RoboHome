"""Opt-in measured straight-worktop preferences; no physical qualification."""
import math
try:
 from .bathroom_relations import _frame, _front_gap
except ImportError:
 from bathroom_relations import _frame, _front_gap
DEFAULTS=dict(enabled=True,prep_target_m=.8,compact_prep_m=.6,prep_clear_height_m=.35,compact_aisle_m=.9,aisle_target_m=1.,fridge_front_target_m=.9,alignment_tolerance_m=.04,connection_gap_m=.03,height_tolerance_m=.05,max_seed_points_per_yaw=16)
def validate_config(config):
 if config is None:return None
 if not isinstance(config,dict) or set(config)-set(DEFAULTS):raise ValueError('unknown kitchen config')
 c=dict(DEFAULTS,**config)
 if type(c['enabled']) is not bool:raise ValueError('enabled must be bool')
 for k,v in c.items():
  if k!='enabled' and (type(v) not in (int,float) or not math.isfinite(v) or v<=0):raise ValueError(k)
 if type(c['max_seed_points_per_yaw']) is not int or c['max_seed_points_per_yaw']>16:raise ValueError('seed cap')
 return c
def active(plan,rid,c):
 return bool(c is not None and c.get('enabled',True) and any(r.get('room_id')==rid and r.get('room_type')=='kitchen' for r in plan.get('rooms',[])))
def semantic(p):
 aliases={'kitchen_counter':'counter','worktop':'counter','kitchen_sink':'sink','sink':'sink','stove':'stove','oven':'stove','cooktop':'stove','cooking':'stove','refrigerator':'fridge','cold_storage':'fridge','range_hood':'hood','kitchen_upper_cabinet':'upper','kitchen_island':'island'}
 for key in ('binding_semantic_key','category','semantic','role','furnishing_function'):
  if p.get(key) in aliases:return aliases[p[key]]
 return None

def _top(p):
 dims=p.get('dimensions_m') or p.get('size_m')
 return p.get('base_z_m',0)+dims[2] if dims and len(dims)>=3 else None

def evaluate(rows,room_id,plan,inner,bounds,front,config):
 c=validate_config(config);out=dict(terms={},measurements=[],unknown_terms=[],physical_qualification_claimed=False)
 if not active(plan,room_id,c):return out
 rows=[p for p in rows if p.get('room_id')==room_id];by={p['entity_id']:p for p in rows}
 kinds={semantic(p) for p in rows};out['missing_functions']=[k for k in ('counter','sink','stove','fridge') if k not in kinds]
 out['optional_installation_status']={k:('present_installation_unverified' if k in kinds else 'not_installed') for k in ('hood','upper','island')};terms=dict(kitchen_prep=0.,kitchen_aisle=0.,kitchen_entry=0.,kitchen_sequence_walk=0.,kitchen_window=0.,kitchen_solid_wall=0.)
 for sink in rows:
  if semantic(sink)!='sink':continue
  parent=by.get(sink.get('supported_by_entity_id') or sink.get('support_entity_id'))
  frame=_frame(parent,bounds,front) if parent else None
  for stove in rows:
   if semantic(stove)!='stove':continue
   value=None
   if frame:
    pb,a,sign=frame;t=1-a;sb=bounds(sink);ob=bounds(stove)
    linked=(stove.get('floor_range_counter_id') or stove.get('supported_by_entity_id') or stove.get('support_entity_id'))==parent['entity_id']
    sf=_frame(stove,bounds,front)
    connected=max(0.,ob[t]-pb[t+2],pb[t]-ob[t+2])<=c['connection_gap_m']
    pt,ot=_top(parent),_top(stove)
    heights=pt is not None and ot is not None and (stove.get('floor_range_counter_id') is None or abs(pt-ot)<=c['height_tolerance_m'])
    if linked and connected and heights and sf and sf[1:]==frame[1:] and abs((pb[a]+pb[a+2]-ob[a]-ob[a+2])/2)<=max(c['alignment_tolerance_m'],abs(pb[a+2]-pb[a]-ob[a+2]+ob[a])/2):
     lo,hi=(sb[t+2],ob[t]) if ob[t]>=sb[t+2] else (ob[t+2],sb[t])
     lo=max(lo,pb[t]);hi=min(hi,pb[t+2]);intervals=[(lo,hi)] if hi>lo else []
     unknown_prop_height=False
     for prop in rows:
      if prop['entity_id'] in (sink['entity_id'],stove['entity_id'],parent['entity_id']):continue
      if (prop.get('supported_by_entity_id') or prop.get('support_entity_id'))!=parent['entity_id']:continue
      b=bounds(prop)
      if min(b[t+2],hi)<=max(b[t],lo) or min(b[a+2],pb[a+2])<=max(b[a],pb[a]):continue
      prop_top=_top(prop)
      if prop_top is None:
       unknown_prop_height=True;continue
      if prop_top<pt-.01 or prop.get('base_z_m',0)>pt+c['prep_clear_height_m']:continue
      intervals=[part for l,h in intervals for part in ((l,min(h,b[t])),(max(l,b[t+2]),h)) if part[1]>part[0]]
     value=None if unknown_prop_height else max((h-l for l,h in intervals),default=0.)
   out['measurements'].append(dict(metric='continuous_prep_m',value=value,target=c['prep_target_m'],status='unknown' if value is None else ('meets_target' if value>=c['prep_target_m'] else 'acceptable_compact' if value>=c['compact_prep_m'] else 'below_compact'),basis='measured_straight_parent_footprint'))
   if value is None:out['unknown_terms'].append('kitchen_prep')
   terms['kitchen_prep']+=1. if value is None else max(0.,1-value/c['prep_target_m'])
 for p in rows:
  if semantic(p) not in ('counter','fridge','stove'):continue
  f=_frame(p,bounds,front)
  if not f:
   out['unknown_terms'].append('kitchen_aisle');terms['kitchen_aisle']+=1.
   out['measurements'].append(dict(entity_id=p['entity_id'],metric='static_front_clearance_m',value=None,status='unknown'))
   continue
  b,a,s=f;gap=_front_gap(p,b,a,s,rows,inner,bounds);target=c['fridge_front_target_m'] if semantic(p)=='fridge' else c['aisle_target_m']
  out['measurements'].append(dict(entity_id=p['entity_id'],metric='static_front_clearance_m',value=gap,target=target,opening_envelope_verified=False))
  terms['kitchen_aisle']+=max(0.,1-gap/target)
 # Entry and walking terms are rectilinear center proxies, never routes.
 entries=[]
 for door in plan.get('doors',[])+plan.get('topology_adjacencies',[]):
  interval=door.get('door_interval_m') or door.get('open_interval_m')
  if room_id in door.get('room_ids',[]) and interval and door.get('wall_orientation') in ('H','V'):
   a=0 if door['wall_orientation']=='V' else 1;q=[0.,0.];q[a]=door['wall_line_m'];q[1-a]=sum(interval)/2;entries.append(q)
 center=lambda p:[(bounds(p)[i]+bounds(p)[i+2])/2 for i in (0,1)]
 scale=max(inner[2]-inner[0]+inner[3]-inner[1],.01)
 distance=lambda a,b:sum(abs(a[i]-b[i]) for i in (0,1))
 for p in rows:
  kind=semantic(p)
  if kind=='fridge':
   value=min((distance(center(p),q) for q in entries),default=None)
   out['measurements'].append(dict(entity_id=p['entity_id'],metric='entry_manhattan_proxy_m',value=value,status='unknown' if value is None else 'proxy'))
   if value is not None:terms['kitchen_entry']+=value/scale
  if kind in ('sink','stove','hood'):
   f=_frame(p,bounds,front)
   windows=[]
   if f:
    b,a,sign=f;t=1-a
    for w in plan.get('windows',[]):
     iv=w.get('window_interval_m');ori='V' if a==0 else 'H'
     if (w.get('room_id')==room_id or room_id in w.get('room_ids',[])) and w.get('wall_orientation')==ori and iv:
      back_distance=abs(w['wall_line_m']-(b[a] if sign>0 else b[a+2]))
      if back_distance<=plan.get('wall_thickness_m',0)/2+.10:
       windows.append(max(0.,iv[0]-b[t+2],b[t]-iv[1])+back_distance)
   value=min(windows) if windows else None
   out['measurements'].append(dict(entity_id=p['entity_id'],metric='window_alignment_proxy_m',value=value,status='unknown' if value is None else 'proxy'))
   if value is None and kind=='sink':terms['kitchen_window']+=1.
   if value is not None:
    if kind=='sink':terms['kitchen_window']+=min(1.,value/scale)
    else:terms['kitchen_solid_wall']+=max(0.,1-value/.6)
 chain=[next((p for p in rows if semantic(p)==kind),None) for kind in ('fridge','sink','stove')]
 if all(chain):
  value=sum(distance(center(a),center(b)) for a,b in zip(chain,chain[1:]));terms['kitchen_sequence_walk']=value/scale
  out['measurements'].append(dict(metric='fridge_sink_stove_manhattan_proxy_m',value=value,route_qualified=False))
 out['terms']=terms;return out
def points(pose,assigned,inner,bounds,front,plan,config):
 c=validate_config(config)
 if not active(plan,pose.get('room_id'),c):return []
 if semantic(pose)=='counter':
  local=_frame(dict(pose,center_xy_m=[0.,0.]),bounds,front)
  if not local:return []
  b,a,sign=local;t=1-a;lo=inner[t]-b[t];hi=inner[t+2]-b[t+2]
  # Soft assembly reserve; actual stove dimensions and all hard gates still decide feasibility.
  reserve=pose.get('_kitchen_range_width_m',.65)
  values=[lo+reserve,hi-reserve,(lo+hi)/2,lo,hi];out=[]
  for value in values:
   if lo<=value<=hi:
    q=[0.,0.];q[t]=value;q[a]=inner[a]-b[a] if sign>0 else inner[a+2]-b[a+2]
    if q not in out:out.append(q)
  return out[:c['max_seed_points_per_yaw']]
 parent=assigned.get(pose.get('floor_range_counter_id'))
 if not parent:return []
 f=_frame(parent,bounds,front);local=_frame(dict(pose,center_xy_m=[0.,0.]),bounds,front)
 if not f or not local or f[1:]!=local[1:]:return []
 b,a,s=f;t=1-a;lb=local[0];out=[]
 for edge,own in ((b[t],lb[t+2]),(b[t+2],lb[t])):
  q=[0.,0.];q[t]=edge-own;q[a]=(b[a]-lb[a]) if s>0 else b[a+2]-lb[a+2]
  if all(inner[i]<=q[i]+lb[i] and q[i]+lb[i+2]<=inner[i+2] for i in (0,1)):out.append(q)
 return out[:c['max_seed_points_per_yaw']]

def parent_assembly_loss(pose,inner,bounds,front,plan,config):
 """Bounded soft lookahead: preserve access to either counter end for range.

 This is space reservation, never a claimed prep measurement or feasibility gate.
 """
 c=validate_config(config)
 if not active(plan,pose.get('room_id'),c) or semantic(pose)!='counter':return 0.
 frame=_frame(pose,bounds,front)
 if not frame:return 2.
 b,a,sign=frame;t=1-a;reserve=pose.get('_kitchen_range_width_m',.65)
 gaps=(b[t]-inner[t],inner[t+2]-b[t+2])
 return 8.*sum(max(0.,1-gap/reserve) for gap in gaps)
