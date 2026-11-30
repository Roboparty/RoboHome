"""Rigid grasp-frame geometry; candidates remain unqualified until contact tests."""
import math
import numpy as np


def wrist_target(object_xyz, hand_yaw_rad, wrist_to_object_xyz):
    c, s = math.cos(hand_yaw_rad), math.sin(hand_yaw_rad)
    rotation = np.array([[c,-s,0.], [s,c,0.], [0.,0.,1.]])
    return (np.asarray(object_xyz)-rotation@np.asarray(wrist_to_object_xyz)).tolist(), rotation.tolist()


def pose_errors(actual, target):
    actual,target=np.asarray(actual),np.asarray(target)
    for matrix in (actual,target):
        if (matrix.shape!=(4,4) or not np.isfinite(matrix).all()
                or not np.allclose(matrix[3],[0,0,0,1],rtol=0,atol=1e-8)
                or not np.allclose(matrix[:3,:3].T@matrix[:3,:3],np.eye(3),rtol=0,atol=1e-6)
                or abs(np.linalg.det(matrix[:3,:3])-1)>1e-6):
            return dict(passed=False,reason='invalid_rigid_transform')
    position = float(np.linalg.norm(actual[:3,3]-target[:3,3]))
    cosine = float((np.trace(actual[:3,:3].T@target[:3,:3])-1)/2)
    rotation = math.acos(max(-1., min(1., cosine)))
    return dict(position_error_m=position, rotation_error_rad=rotation,
                passed=position <= .01 and rotation <= math.radians(5.))
