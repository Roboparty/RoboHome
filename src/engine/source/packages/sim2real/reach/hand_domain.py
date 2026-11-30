"""Sample each moving branch's complete declared motor range independently."""
import itertools
import numpy as np
from .solver_profile import LEFT_HAND_CLOSED
from ..native.contact_closure import CLOSURE_PROFILE,closure_goal


def hand_domain_samples():
    knots=[closure_goal(t) for t in (0.,CLOSURE_PROFILE['preshape_s'],
        CLOSURE_PROFILE['near_contact_s'],CLOSURE_PROFILE['full_target_s'])]
    knots.append(np.asarray(LEFT_HAND_CLOSED))
    low=np.min(knots,axis=0);high=np.max(knots,axis=0)
    if low[0]!=0. or high[0]!=0.:raise ValueError('Thumb abduction needs its own additional domain')
    a=sorted(set(np.linspace(low[1],high[1],11).tolist()+[float(k[1]) for k in knots]))
    b=sorted(set(np.linspace(low[2],high[2],11).tolist()+[float(k[2]) for k in knots]))
    fractions=np.linspace(0.,1.,11).tolist();samples=[]
    for i,j in itertools.product(a,b):
        samples.append(dict(kind='thumb_2d',thumb1_rad=i,thumb2_rad=j,targets_rad=[0.,i,j,0.,0.,0.,0.]))
    for fraction in fractions:
        q=np.asarray(LEFT_HAND_CLOSED)*fraction;q[:3]=0.
        samples.append(dict(kind='opposing_finger_branches',fraction=fraction,targets_rad=q.tolist()))
    return dict(scope='sampled_cartesian_thumb_joint_domain_and_independent_opposing_branches',
        thumb_grid_rad=dict(thumb1=a,thumb2=b),finger_fractions=fractions,
        range_min_rad=low.tolist(),range_max_rad=high.tolist(),samples=samples,
        combined_thumb_finger_self_geometry_requires_separate_queries=True)
