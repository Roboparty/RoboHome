"""Read the authored revolute basis; an offset leaf centroid is not its axis."""
import math


def read_joint_pose(bpy, door):
    identifier = door['door_id']
    leaf = bpy.data.objects.get('door_leaf__' + identifier)
    rig = bpy.data.objects.get('door_hinge_joint__' + identifier)
    if leaf is None or rig is None or leaf.parent != rig:
        raise ValueError('Missing leaf/revolute hierarchy: ' + identifier)
    if rig.get('joint_type') != 'revolute' or rig.get('joint_axis') != 'Z':
        raise ValueError('Unsupported generated joint: ' + identifier)
    hinge = [float(value) for value in rig.matrix_world.translation]
    closed = float(rig['closed_yaw_deg'])
    sign = rig['opening_sign']
    lower, upper = float(rig['lower_limit_deg']), float(rig['upper_limit_deg'])
    values = [*hinge, closed, lower, upper]
    if (not all(math.isfinite(value) for value in values)
            or type(sign) is not int or sign not in (-1, 1) or lower >= upper):
        raise ValueError('Invalid generated joint metadata: ' + identifier)
    leaf_pivot = list(leaf['hinge_xy_m'])
    if (len(leaf_pivot) != 2 or any(not math.isfinite(float(value)) for value in leaf_pivot)
            or any(abs(float(a)-b) > 1e-5 for a, b in zip(leaf_pivot, hinge[:2]))):
        raise ValueError('Leaf and joint pivots differ: ' + identifier)
    matrix = rig.matrix_world
    x_axis = [float(matrix[i][0]) for i in range(3)]
    y_axis = [float(matrix[i][1]) for i in range(3)]
    z_axis = [float(matrix[i][2]) for i in range(3)]
    if (abs(x_axis[2]) > 1e-5 or abs(z_axis[0]) > 1e-5 or abs(z_axis[1]) > 1e-5
            or abs(z_axis[2]-1.) > 1e-5 or abs(math.hypot(*x_axis[:2])-1.) > 1e-5
            or any(not math.isfinite(value) for value in x_axis+y_axis+z_axis)
            or any(abs(a-b) > 1e-5 for a, b in zip(y_axis, [-x_axis[1], x_axis[0], 0.]))):
        raise ValueError('Generated joint is not an unscaled world-Z revolute: ' + identifier)
    authored = math.degrees(math.atan2(x_axis[1], x_axis[0]))
    opening = ((authored-closed+180.) % 360. - 180.)*sign
    if opening < lower-1e-4 or opening > upper+1e-4:
        raise ValueError('Authored joint pose violates its limits: ' + identifier)
    return dict(hinge_xyz_m=hinge, closed_yaw_deg=closed, authored_yaw_deg=authored,
                opening_sign=sign, authored_opening_deg=opening, limits_deg=[lower, upper],
                pose_source='saved_revolute_transform_and_explicit_joint_metadata')
