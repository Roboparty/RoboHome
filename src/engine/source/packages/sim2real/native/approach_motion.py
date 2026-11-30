"""Collision-aware staging targets; native dynamics still validate every motion."""
import numpy as np


def raised_wrist(initial, support_height):
    target=np.array(initial,dtype=float,copy=True)
    target[2,3]=max(target[2,3],support_height+.15)
    return target


def visible_ceiling_paths(meshes):
    return [mesh['prim_path'] for mesh in meshes if mesh['name'].startswith('ceiling__')]


def convergence_status(now,deadline,passed,since):
    since=(now if since is None else since) if passed else None
    if since is not None and now-since>=.2-1e-9: return 'ready',since
    return ('failed' if now>deadline else 'waiting'),since


def turn_before_translation(approaching,manipulation_phase):
    """Approach turns precede translation; manipulation retains position hold."""
    return bool(approaching) and manipulation_phase in (None,'carry')


