"""Select an actual scene-query-visible target view without changing geometry."""
import math
import numpy as np


def validate_query_control(hit,expected_paths):
    path=str(hit.get('collision',''))
    distance=float(hit.get('distance',float('nan')))
    if (not hit.get('hit') or not math.isfinite(distance) or distance<0
            or not any(path==p or path.startswith(p+'/') for p in expected_paths)):
        raise ValueError('Scene query known-surface positive control failed')
    return dict(passed=True,collision=path,distance_m=distance,expected_paths=expected_paths)


def choose_target_view(target,raycast,previous_index=None):
    target=np.asarray(target,dtype=float)
    if target.shape!=(3,) or not np.isfinite(target).all(): raise ValueError('Invalid camera target')
    offsets=[[-.8,.3,.5],[-.8,-.3,.5],[-.6,.6,.7],[-.6,-.6,.7],
             [.6,.6,.7],[.6,-.6,.7],[.8,.3,.5],[.8,-.3,.5],
             [0,.9,.6],[0,-.9,.6],[-.8,.8,1.6],[.8,.8,1.6]]
    probes=[target,target+np.array([.03,0,.02]),target+np.array([0,.03,.02])]
    candidates=[]
    for index,offset in enumerate(offsets):
        eye=target+offset;rays=[]
        for probe in probes:
            direction=probe-eye;distance=float(np.linalg.norm(direction));direction/=distance
            hit=raycast(tuple(eye),tuple(direction),distance,True)
            path=str(hit.get('collision',''))
            present=bool(hit.get('hit',bool(path)))
            length=float(hit.get('distance',distance))
            if not math.isfinite(length): raise ValueError('Nonfinite camera ray hit')
            is_target=path=='/World/envs/env_0/TaskObject' or path.startswith('/World/envs/env_0/TaskObject/')
            visible=not present or is_target or length>=distance-.005
            rays.append(dict(visible=visible,hit_path=path,hit_distance_m=length,probe_xyz=probe.tolist()))
        candidates.append(dict(candidate_index=index,visible_probe_count=sum(r['visible'] for r in rays),rays=rays))
    best=max(candidates,key=lambda row:(row['visible_probe_count'],row['candidate_index']==previous_index,-row['candidate_index']))
    best.update(target_line_of_sight=best['visible_probe_count']>=2,
                all_candidate_visible_counts=[r['visible_probe_count'] for r in candidates],
                render_visibility_requires_frame_review=True)
    return (target+offsets[best['candidate_index']]).tolist(),target.tolist(),best
