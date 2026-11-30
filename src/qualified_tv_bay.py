"""Narrow coarse-box deferral; source verification and saved-mesh gates still apply."""


def qualified_tv_bay_bbox_overlap(parent, child):
    """Defer only a directly supported TV inside its source-qualified native bay.

    Arguments are ordered parent/child. Call in both orders at an unordered
    pair check. True is NOT mesh collision, dynamics, or robot acceptance.
    This function is self-contained for intentional insertion into joint_layout.
    """
    import copy
    import math
    from layout_surface_feedback import identity
    from source_support import support_mode
    from support_regions import errors as support_errors
    from functional_asset_policy import errors as functional_errors
    from joint_layout import front_vector

    def number(value):
        return type(value) in (int, float) and math.isfinite(value)

    def vector(value, size):
        return isinstance(value, (list, tuple)) and len(value) == size and all(number(v) for v in value)

    try:
        if (child.get('role') != 'television'
                or parent.get('binding_semantic_key', parent.get('layout_slot_id')) != 'media_console'
                or not parent.get('entity_id') or parent['entity_id'] == child.get('entity_id')
                or not parent.get('room_id') or parent['room_id'] != child.get('room_id')
                or (child.get('supported_by_entity_id') or child.get('support_entity_id')) != parent['entity_id']
                or support_mode(child) != 'surface'):
            return False
        for pose in (parent, child):
            if (not number(pose.get('uniform_scale')) or pose['uniform_scale'] != 1.
                    or not vector(pose.get('dimensions_m'), 3) or min(pose['dimensions_m']) <= 0
                    or not vector(pose.get('center_xy_m'), 2)
                    or not number(pose.get('base_z_m')) or not number(pose.get('yaw_deg'))):
                return False
        row = parent.get('_surface_feedback') or {}
        expected = identity(parent)
        if (not all(expected.get(k) for k in ('asset_id', 'asset_sha256', 'runtime_sha256', 'canonical_transform'))
                or not vector(expected['canonical_transform'], 16)
                or row.get('identity') != expected
                or row.get('method') not in ('actual_imported_upward_triangles_at_identity_pose',
                                              'actual_imported_upward_triangles_inverse_rigid_pose')
                or not number(row.get('source_scale')) or row['source_scale'] != 1.
                or not row.get('evidence_sha256') or not row.get('evidence_path')):
            return False
        triangles = row.get('triangles_xyz_m')
        if (not isinstance(triangles, list) or not triangles
                or any(not isinstance(t, (list, tuple)) or len(t) != 3
                       or any(not vector(p, 3) for p in t) for t in triangles)):
            return False
        bay = (parent.get('source_functional_layout') or {}).get('television_support') or {}
        height = bay.get('height_m')
        selected = row.get('functional_surface_height_m')
        volume = bay.get('free_volume_bounds_xyz_m')
        if (not number(height) or not number(selected) or abs(height-selected) > .001
                or not vector(bay.get('center_xy_m'), 2)
                or not isinstance(volume, (list, tuple)) or len(volume) != 2
                or not all(vector(v, 3) for v in volume)
                or any(volume[0][i] >= volume[1][i] for i in range(3))
                or not any(number(p.get('height_m')) and number(p.get('area_m2'))
                           and p['area_m2'] >= .05 and abs(p['height_m']-height) < .001
                           for p in row.get('upward_planes', []))):
            return False
        checked = copy.deepcopy(child)
        if support_errors(parent, checked):
            return False
        if functional_errors(checked, {parent['entity_id']: parent}, {'rooms': []}, front_vector):
            return False
        return True
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        # Incomplete/invalid evidence stays unqualified; never bypass a gate.
        return False
