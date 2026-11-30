"""Deterministic functional grouping and extra exact distance-domain samples."""
import math


def distance_band_points(entity,assigned,relations,front_vector):
    """Add min/mid/max distance samples; retain exact original relation checks."""
    result=[]
    eid=entity['entity_id']
    for rel in relations:
        if rel.get('kind')!='distance':continue
        other=(rel['object'] if rel['subject']==eid else
               rel['subject'] if rel['object']==eid else None)
        if other not in assigned:continue
        lo,hi=rel['minimum_m'],rel['maximum_m']
        if not (type(lo) in (int,float) and type(hi) in (int,float)
                and math.isfinite(lo) and math.isfinite(hi) and 0<=lo<=hi):
            continue  # request validation/exact constraints retain authority
        partner=assigned[other]
        direction=front_vector(partner)
        norm=math.hypot(*direction)
        if norm<=1e-12:continue
        for distance in (lo,(lo+hi)/2,hi):
            result.append([partner['center_xy_m'][i]+distance*direction[i]/norm for i in (0,1)])
    return result


def surface_points(parent,pose,entity,points,request,front_vector):
    """Centered surface TVs have a singleton domain before costly support sampling.

    The existing final constrain_tv_points call replaces its input by exactly
    this singleton (or [] for yaw mismatch). Exact contact_pose/errors still
    validate the resulting pose; no parent/child pair is rejected by sampling.
    """
    from functional_asset_policy import enabled,television_pair,constrain_tv_points
    if enabled(request) and television_pair(entity):
        return constrain_tv_points(entity,pose,parent,points,front_vector)
    from support_regions import feasible_centers
    return feasible_centers(parent,pose,points)
