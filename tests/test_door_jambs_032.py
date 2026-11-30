"""032: doors must keep a solid jamb clear of the perpendicular walls at the ends of their shared wall.

Production cases queue_000900 / queue_000857 had a 1.0 m door on a 1.22 m shared wall (0.11 m to each corner);
the shell then had a notch beside the frame and the saved-opening ray check failed in build-shell.
"""
import copy

from adaptive_shell import ensure_door_jambs


def _plan(door_interval, *, hallway=(3.95, 5.7, 8.28, 6.92), guest=(8.28, 5.7, 12.54, 10.56), fixed=False, extra_doors=()):
    door = dict(door_id='door__hallway__guest', room_ids=['hallway', 'guest'], room_types=['hallway', 'guest_bedroom'],
                wall_orientation='V', wall_line_m=8.28, door_interval_m=list(door_interval),
                door_width_m=round(door_interval[1] - door_interval[0], 4), source='circulation_graph_selected_v8')
    if fixed:
        door['fixed'] = True
    return dict(wall_thickness_m=0.2,
                rooms=[dict(room_id='hallway', room_type='hallway', bounds_m=list(hallway)),
                       dict(room_id='guest', room_type='guest_bedroom', bounds_m=list(guest))],
                doors=[door, *extra_doors],
                topology_adjacencies=[dict(room_ids=['hallway', 'guest'], door_id='door__hallway__guest',
                                           door_interval_m=list(door_interval))])


def test_q900_short_wall_keeps_its_one_metre_door():
    # 1.22 m shared wall cannot hold a 1.0 m door plus two 0.15 m jambs; width is contractual, so nothing moves.
    out = ensure_door_jambs(_plan([5.81, 6.81]))
    assert out['doors'][0]['door_interval_m'] == [5.81, 6.81]
    assert out['adaptive_shell_door_jambs'][0]['status'] == 'unchanged_shared_wall_too_short'


def test_door_near_corner_of_longer_wall_slides_and_updates_adjacency():
    out = ensure_door_jambs(_plan([5.75, 6.75], hallway=(3.95, 5.7, 8.28, 7.5)))
    assert out['doors'][0]['door_interval_m'] == [5.85, 6.85]
    assert out['topology_adjacencies'][0]['door_interval_m'] == [5.85, 6.85]


def test_door_on_long_wall_slides_without_narrowing():
    out = ensure_door_jambs(_plan([5.75, 6.75], hallway=(3.95, 5.7, 8.28, 8.5)))
    lo, hi = out['doors'][0]['door_interval_m']
    assert abs((hi - lo) - 1.0) < 1e-9 and abs(lo - 5.85) < 1e-9


def test_compliant_door_is_untouched():
    plan = _plan([6.0, 6.8], hallway=(3.95, 5.7, 8.28, 7.2))
    assert ensure_door_jambs(plan) == plan


def test_fixed_door_is_never_moved():
    plan = _plan([5.81, 6.81], fixed=True)
    assert ensure_door_jambs(plan) == plan


def test_too_short_wall_is_reported_and_left_alone():
    out = ensure_door_jambs(_plan([5.75, 6.55], hallway=(3.95, 5.7, 8.28, 6.6)))   # 0.9 m wall, needs >= 1.2 m
    assert out['doors'][0]['door_interval_m'] == [5.75, 6.55]
    assert out['adaptive_shell_door_jambs'][0]['status'] == 'unchanged_shared_wall_too_short'


def test_neighbour_door_on_same_wall_blocks_the_move():
    other = dict(door_id='door__x__guest', room_ids=['x', 'guest'], wall_orientation='V', wall_line_m=8.28,
                 door_interval_m=[6.8, 7.7])
    plan = _plan([5.75, 6.75], hallway=(3.95, 5.7, 8.28, 7.5), extra_doors=[other])
    out = ensure_door_jambs(plan)
    assert out['doors'][0]['door_interval_m'] == [5.75, 6.75]
    assert out['adaptive_shell_door_jambs'][0]['status'] == 'unchanged_neighbour_door'


def test_input_plan_is_not_mutated():
    plan = _plan([5.81, 6.81])
    before = copy.deepcopy(plan)
    ensure_door_jambs(plan)
    assert plan == before
