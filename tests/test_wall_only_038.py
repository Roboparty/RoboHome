"""038: wall-only furniture (bookcase by default) keeps only poses whose back stands on a wall."""
import joint_layout as joint

ROOM = dict(room_id='living', room_type='living_room', bounds_m=[0., 0., 5., 4.])
PLAN = dict(wall_thickness_m=.2, rooms=[ROOM], windows=[], doors=[])


def _pose(center, yaw, role='bookcase', axis='-Y'):
    return dict(entity_id='b', room_id='living', role=role, category=role, center_xy_m=list(center), yaw_deg=yaw,
                dimensions_m=[1.6, 0.4, 2.0], canonical_front_axis=axis)


def test_back_gap_against_north_wall_is_zero():
    # front -Y at yaw 0: back faces north; inner north face y=3.9, depth 0.4 -> centre y=3.7
    assert abs(joint.wall_backed_gap(_pose([2.5, 3.7], 0.), ROOM, PLAN)) < 1e-9


def test_floating_pose_gap_is_measured():
    assert abs(joint.wall_backed_gap(_pose([2.5, 3.1], 0.), ROOM, PLAN) - 0.6) < 1e-9


def test_positions_filters_floating_bookcase(monkeypatch):
    monkeypatch.setenv('RHG_WALL_ONLY_ROLES', 'bookcase')
    poses = [_pose([2.5, 3.7], 0.), _pose([2.5, 3.1], 0.)]
    monkeypatch.setattr(joint, '_positions_impl', lambda *a, **k: list(poses))
    out = joint.positions(_pose([2.5, 3.7], 0.), {}, ROOM, PLAN, {}, {})
    assert [p['center_xy_m'] for p in out] == [[2.5, 3.7]]


def test_other_roles_and_switch_off_are_untouched(monkeypatch):
    poses = [_pose([2.5, 3.1], 0., role='sofa')]
    monkeypatch.setattr(joint, '_positions_impl', lambda *a, **k: list(poses))
    assert len(joint.positions(poses[0], {}, ROOM, PLAN, {}, {})) == 1
    book = [_pose([2.5, 3.1], 0.)]
    monkeypatch.setattr(joint, '_positions_impl', lambda *a, **k: list(book))
    monkeypatch.setenv('RHG_WALL_ONLY_ROLES', '')
    assert len(joint.positions(book[0], {}, ROOM, PLAN, {}, {})) == 1
