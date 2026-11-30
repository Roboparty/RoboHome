"""Optional reviewed countertop props; preserve original prep and fridge landing."""
import copy
import math

from kitchen_completion_layout import overlap


def append_counter_props(layout,catalog):
    result=copy.deepcopy(layout)
    added=result['added_entities'];existing=result['existing_entities']
    counters=[e for e in added if e.get('category')=='kitchen_counter']
    fridges=[e for e in existing if e.get('category')=='refrigerator']
    evaluated=0;count=0;used=set()
    for asset in catalog[:32]:
        if count>=2 or evaluated>=32:break
        if asset.get('category')!='kettle' or asset['asset_id'] in used:continue
        used.add(asset['asset_id'])
        placed=False
        if asset.get('reviewed_installation')=='surface' and asset.get('canonical_front_axis')=='-Y':
            for counter in reversed(counters):
                if evaluated>=32:break
                evaluated+=1
                b=counter['world_bbox_m'];f=counter['world_front_vector_xy']
                a=0 if abs(f[0])>.5 else 1;t=1-a
                # Keep the first landing module beside the fridge completely clear.
                if any(math.hypot(*[max(0,b[0][i]-q['world_bbox_m'][1][i],q['world_bbox_m'][0][i]-b[1][i]) for i in (0,1)])<.10 for q in fridges):continue
                w,d,h=asset['dimensions_m']
                if w+.10>b[1][t]-b[0][t] or d+.13>b[1][a]-b[0][a]:continue
                center=[0.,0.];center[t]=(b[0][t]+b[1][t])/2
                center[a]=b[0][a]+.08+d/2 if f[a]>0 else b[1][a]-.08-d/2
                ext=[0.,0.];ext[t]=w/2;ext[a]=d/2
                box=[[center[i]-ext[i] for i in (0,1)]+[b[1][2]+.001],
                     [center[i]+ext[i] for i in (0,1)]+[b[1][2]+.001+h]]
                if any(overlap(box,e['world_bbox_m']) for e in existing+added):continue
                row=copy.deepcopy(asset)
                row.update(entity_id='completion__prop_%02d'%(count+1),room_id=counter['room_id'],
                           world_bbox_m=box,center_xy_m=center,base_z_m=box[0][2],
                           yaw_deg=counter['yaw_deg'],world_front_vector_xy=list(f),
                           support_entity_id=counter['entity_id'],supported_by_entity_id=counter['entity_id'],
                           uniform_scale=1.,unit_scale=1.,role='small_appliance')
                added.append(row);count+=1;placed=True;break
        if not placed:result['omissions'].append(dict(asset_id=asset['asset_id'],reason='Optional prop omitted: no reviewed free supplemental countertop away from fridge landing'))
        else:result['omissions']=[r for r in result['omissions'] if r.get('asset_id')!=asset['asset_id']]
    result['metrics'].update(counter_props_added=count,prop_candidates_evaluated=evaluated)
    return result
