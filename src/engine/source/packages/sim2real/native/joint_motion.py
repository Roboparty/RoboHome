"""Bounded joint interpolation for a screened retraction path."""
import numpy as np


def joint_path(start,end,alpha,lower,upper):
    arrays=[np.asarray(value,dtype=float) for value in (start,end,lower,upper)]
    if any(value.shape!=arrays[0].shape or not np.all(np.isfinite(value)) for value in arrays):
        raise ValueError('Invalid joint path dimensions or finite values')
    start,end,lower,upper=arrays
    if not 0<=alpha<=1 or np.any(lower>upper):
        raise ValueError('Invalid interpolation fraction or bounds')
    if any(np.any(value<lower) or np.any(value>upper) for value in (start,end)):
        raise ValueError('Joint path endpoint outside native limits')
    return (1-alpha)*start+alpha*end
