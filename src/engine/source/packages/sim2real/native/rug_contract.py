"""Fail-closed route obligations, separate from observed scene rug contacts."""
import math

if __package__:
    from .protocol import filtered_contact_peak
else:
    from protocol import filtered_contact_peak


def validate_rug_contract(contract,task,manifest,task_sha):
    expected=dict(task_sha256=task_sha,source_meshes_sha256=manifest.get('source_meshes_sha256'),
        source_blend_sha256=manifest.get('source_blend_sha256'),collision_usd_sha256=manifest.get('usd_sha256'))
    if (contract.get('schema')!='rhg.saved-mesh-rug-route-contract.v1'
            or contract.get('passed') is not True or contract.get('all_source_inputs_unchanged') is not True
            or not contract.get('source_bindings') or not all(v is True for v in contract['source_bindings'].values())
            or any(value is None or contract.get(key)!=value for key,value in expected.items())
            or contract.get('route_waypoints_xy_m')!=task.get('route_waypoints_xy_m')):
        raise ValueError('Invalid rug contract source binding')
    inventory=sorted(e['entity_id'] for e in manifest['entities'] if e['category'] in ('rug','carpet'))
    observed=contract.get('observed_rugs',[])
    if sorted(row['entity_id'] for row in observed)!=inventory or len(set(inventory))!=len(inventory):
        raise ValueError('Rug contract does not cover saved scene inventory')
    from shapely.geometry import LineString,shape
    route=LineString(task['route_waypoints_xy_m']);required=[]
    for row in observed:
        footprint=shape(row['actual_projected_footprint_geojson'])
        if footprint.is_empty or not footprint.is_valid or footprint.area<=0:
            raise ValueError('Invalid saved rug footprint')
        crossing=route.intersects(footprint)
        if row['route_contact_required'] is not crossing or row['centerline_intersects'] is not crossing:
            raise ValueError('Rug obligation differs from saved footprint and route')
        if crossing:required.append(row['entity_id'])
    if sorted(required)!=sorted(contract['required_rug_entity_ids']):
        raise ValueError('Required rug list differs from measured route')
    return inventory,sorted(required)


def checked_rugs(row,observed,mesh_counts):
    try:
        keys={identifier+':'+side for identifier in observed for side in ('left','right')}
        raw=row['rug_foot_contact_vectors_w_N'];foot=row['rug_foot_contact_N'];reported=row['rug_contact_N']
        if set(raw)!=keys or set(foot)!=keys or set(reported)!=set(observed):
            raise ValueError('Incomplete rug contact coverage')
        for identifier in observed:
            count=mesh_counts[identifier]
            if (not isinstance(count,int) or count<=0
                    or any(len(raw[identifier+':'+side])!=count for side in ('left','right'))):
                raise ValueError('Incomplete rug mesh partner coverage')
        peaks={key:filtered_contact_peak(raw[key]) for key in keys}
        measured={identifier:max(peaks[identifier+':left'],peaks[identifier+':right']) for identifier in observed}
        for actual,values in ((peaks,foot),(measured,reported)):
            for key,value in actual.items():
                if not math.isfinite(values[key]) or abs(values[key]-value)>max(.010001,1.e-5*value):
                    raise ValueError('Rug contact differs from raw foot forces')
        return measured
    except (KeyError,TypeError,IndexError) as error:
        raise ValueError('Missing raw rug contact evidence') from error
