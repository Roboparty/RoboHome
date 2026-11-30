"""Exclude bed-head window candidates before constructing the shell plan."""
import copy
import math


def bed_head_spans(entities):
    spans=[]
    for entity in entities:
        if entity.get('binding_semantic_key',entity.get('role')) != 'bed':
            continue
        side=entity.get('wall_anchor')
        if side not in {'N','S','E','W'}:
            continue
        width,depth,*_=entity.get('dimensions_m') or entity.get('dimensions_hint_m') or entity['slot_dimensions_m']
        yaw=math.radians(entity.get('yaw_deg',entity.get('contract_yaw_deg',0)))
        parallel=abs(math.cos(yaw))*width+abs(math.sin(yaw))*depth if side in {'N','S'} else abs(math.sin(yaw))*width+abs(math.cos(yaw))*depth
        center=float(entity['center_xy_m'][0 if side in {'N','S'} else 1])
        spans.append({'room_id':entity['room_id'],'entity_id':entity.get('entity_id') or entity['slot_id'],'side':side,
                      'interval_m':[center-parallel/2-.05,center+parallel/2+.05]})
    return spans


def window_head_span(window,spans):
    lo,hi = map(float,window.get('window_interval_m',[0,0]))
    return next((span for span in spans if window.get('room_id') == span['room_id']
                 and window.get('side') == span['side']
                 and min(hi,span['interval_m'][1])-max(lo,span['interval_m'][0]) > .001),None)


def initialize_bed_window_exclusions(plan,entities):
    spans=bed_head_spans(entities)
    plan['bed_head_window_contract']={'schema':'rhg.bed_head_window_contract.v1','blocked_spans':spans,
                                     'exclusion_stage':'window_candidate_generation',
                                     'excluded_windows':[],'intentional_windowless_rooms':[]}


def bed_window_candidate_allowed(plan,window):
    contract=plan.get('bed_head_window_contract',{})
    match=window_head_span(window,contract.get('blocked_spans',[]))
    if match is None:
        return True
    excluded=dict(window,exclusion_reason='bed_headboard_wall_span',bed_entity_id=match['entity_id'])
    records=contract['excluded_windows']
    if excluded not in records:
        records.append(excluded)
    return False


def finish_bed_window_exclusions(plan,windows):
    contract=plan.get('bed_head_window_contract')
    if contract and contract.get('exclusion_stage') == 'window_candidate_generation':
        contract['intentional_windowless_rooms']=sorted({row['room_id'] for row in contract['excluded_windows']}
            - {row['room_id'] for row in windows})


def synchronize_final_bed_windows(manifest):
    plan=manifest.get('floor_plan',{})
    spans=bed_head_spans(manifest['entities'])
    conflicts=[window for window in plan.get('windows',[]) if window_head_span(window,spans)]
    if conflicts:
        raise ValueError('Final bed conflicts with generated window: '+str([row['window_id'] for row in conflicts]))
    retained={window['window_id'] for window in plan.get('windows',[])}
    metric=manifest.get('metric_layout_contract',{})
    if 'windows' in metric and {window['window_id'] for window in metric['windows']} != retained:
        raise ValueError('Generated window plan and metric contract differ')
    contract=plan.get('bed_head_window_contract',{'schema':'rhg.bed_head_window_contract.v1','blocked_spans':spans,
        'exclusion_stage':'window_candidate_generation','excluded_windows':[],'intentional_windowless_rooms':[]})
    manifest['bed_head_window_contract']=copy.deepcopy(contract)
    return []


def verify_generated_bed_windows(bpy,baseline_plan,final_plan):
    if baseline_plan.get('windows',[]) != final_plan.get('windows',[]):
        raise ValueError('Generated window plan changed after shell construction')
    contract=baseline_plan.get('bed_head_window_contract',{})
    excluded_windows=contract.get('excluded_windows',[]) or contract.get('removed_windows',[])
    report={'removed_window_ids':[],'removed_object_names':[],'replacement_walls':[],
            'exclusion_stage':contract.get('exclusion_stage','legacy_generation_contract'),
            'verified_excluded_window_ids':[],'passed':True}
    for window in excluded_windows:
        wid=window['window_id']
        names={'glass__'+wid,'wall__window_sill_infill__'+wid,'wall__window_lintel_infill__'+wid,
               'baseboard__window_sill_infill__'+wid}
        objects=[obj for obj in bpy.context.scene.objects if obj.name in names or obj.name.startswith('frame__'+wid+'__')]
        if objects:
            raise ValueError('Generated bed-head window geometry remains: '+wid)
        report['verified_excluded_window_ids'].append(wid)
    return report


def actual_bed_window_conflicts(plan,entities,measurements):
    actual={row['entity_id']:row for row in measurements}
    failures=[]
    for entity in entities:
        if entity.get('binding_semantic_key',entity.get('role')) != 'bed':continue
        side=entity.get('wall_anchor')
        if side not in {'N','S','E','W'}:continue
        axis=0 if side in {'N','S'} else 1
        low,high=actual[entity['entity_id']]['world_bbox_m']
        for window in plan.get('windows',[]):
            lo,hi=map(float,window['window_interval_m'])
            if window.get('room_id') == entity['room_id'] and window.get('side') == side and min(hi,high[axis])-max(lo,low[axis]) > .001:
                failures.append({'bed_entity_id':entity['entity_id'],'window_id':window['window_id'],
                                 'actual_head_wall_span_m':[low[axis],high[axis]]})
    return failures
