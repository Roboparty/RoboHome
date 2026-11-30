"""Residential window opening rules and glazing parameters (pure Python, no Blender).

Source: 住宅窗户开洞规则与玻璃划分参数.md (GB 50096-2011, GB 55038-2025, JGJ 113-2015 as summarised there; the code-book values
must be checked against the current editions before they are relied on). "Typical" values are engineering practice, not mandatory.

Used by the plan generator (size, sill and head per room type, a second window when the floor-area ratio is not met, a ventilation
window for bathrooms), the Blender shell builder (leaf layout, transom, frosted glass) and the layout audit (ratio, geometry, glass).
All lengths in metres, areas in square metres.
"""
import math

RULES_VERSION = 'rhg.window_rules.v1'
WALL_THICKNESS_DEFAULT_M = 0.2

# --- per room kind ---------------------------------------------------------------------------------------------------------------
# daylight: minimum window-to-floor ratio (opening area / floor area); vent: minimum openable area / floor area; vent_abs: absolute floor
# for the openable area; width/height/sill: typical opening; max_windows: how many openings the generator may use to reach the ratio.
ROOM_RULES = {
    'bedroom':  dict(daylight=1 / 7, vent=1 / 20, vent_abs=None, width=(1.5, 1.8), height=1.5, sill=0.90, max_windows=2, finish='clear', required=True),
    'living':   dict(daylight=1 / 7, vent=1 / 20, vent_abs=None, width=(2.4, 3.6), height=1.5, sill=0.90, max_windows=2, finish='clear', required=True),
    'dining':   dict(daylight=1 / 7, vent=None, vent_abs=None, width=(1.2, 1.8), height=1.5, sill=0.90, max_windows=1, finish='clear', required=False),
    'kitchen':  dict(daylight=1 / 7, vent=1 / 10, vent_abs=0.6, width=(1.2, 1.5), height=1.35, sill=1.05, max_windows=1, finish='clear', required=True),
    'bathroom': dict(daylight=None, vent=1 / 10, vent_abs=0.6, width=(0.6, 0.9), height=0.90, sill=1.50, max_windows=1, finish='frosted', required=False),
    'balcony':  dict(daylight=None, vent=None, vent_abs=None, width=None, height=2.45, sill=0.30, max_windows=1, finish='clear', required=False),
}
KIND_BY_ROOM_TYPE = {
    'master_bedroom': 'bedroom', 'guest_bedroom': 'bedroom', 'bedroom': 'bedroom', 'second_bedroom': 'bedroom', 'study': 'bedroom',
    'living_room': 'living', 'living': 'living', 'dining_room': 'dining', 'dining': 'dining', 'kitchen': 'kitchen',
    'bathroom': 'bathroom', 'bath': 'bathroom', 'toilet': 'bathroom', 'balcony': 'balcony',
}
KIND_BY_ROOM_ID = {'master': 'bedroom', 'guest': 'bedroom', 'living': 'living', 'dining': 'dining', 'kitchen': 'kitchen', 'bath': 'bathroom',
                   'balcony': 'balcony'}

# --- ratio bookkeeping -----------------------------------------------------------------------------------------------------------
LOW_PART_EXCLUDED_BELOW_M = 0.5          # opening below 0.5 m above the floor does not count towards the window-to-floor ratio
RATIO_DESIGN_MARGIN = 1.15               # aim above the minimum
DEEP_ROOM_MARGIN = 1.30                  # depth >= 2.5 x window height: aim higher
DEEP_ROOM_DEPTH_FACTOR = 2.5
THROUGH_BALCONY_MARGIN = 1.25            # the room's light passes a balcony window as well (20-30 %)
# --- opening geometry ------------------------------------------------------------------------------------------------------------
MIN_PIER_M = 0.20                        # wall left between an opening and a wall end / corner (structural minimum 0.12)
MIN_OPENING_GAP_M = 0.40                 # wall left between two openings on the same wall
HEAD_BELOW_CEILING_M = 0.25              # beam / lintel allowance: head <= wall height - 0.25 (2.4-2.7 for 2.8-3.0 m storeys)
GUARD_SILL_M = 0.90                      # a non-balcony window with a lower sill needs a guard or safety glass
# --- glazing ---------------------------------------------------------------------------------------------------------------------
FRAME_EDGE_M = 0.070                     # visible frame width 60-80 mm
MULLION_M = 0.060                        # visible mullion width 50-70 mm
CASEMENT_LEAF_M = (0.5, 0.9)
SLIDING_LEAF_M = (0.9, 1.5)
TRANSOM_MIN_WINDOW_HEIGHT_M = 1.8        # tall windows get a fixed transom
TRANSOM_HEIGHT_M = 0.5                   # 0.4-0.6
SAFETY_PANE_AREA_M2 = 1.5                # a single pane larger than this must be safety glass
SAFETY_BOTTOM_EDGE_M = 0.5               # pane bottom edge lower than this above the finished floor: safety glass
SAFETY_STOREYS = 7                       # external opening windows from this storey count up
GLASS_STANDARD = '5+12A+5'               # insulating unit, about 22 mm
GLASS_SAFETY = '6+12A+6 tempered'
OPENABLE_FRACTION = {'casement': 0.85, 'sliding2': 0.5, 'sliding3': 0.67, 'fixed': 0.0}


def kind_of(room_type=None, room_id=None):
    return KIND_BY_ROOM_TYPE.get(str(room_type)) or KIND_BY_ROOM_ID.get(str(room_id))


def floor_area(room, wall_thickness=WALL_THICKNESS_DEFAULT_M):
    x0, y0, x1, y1 = room['bounds_m']
    return max(0.0, (x1 - x0 - wall_thickness) * (y1 - y0 - wall_thickness))


def vertical(kind, wall_height):
    """(sill, head) for a room kind; head never above wall height - 0.25."""
    rule = ROOM_RULES.get(kind)
    if rule is None:
        return None
    sill = rule['sill']
    head = min(sill + rule['height'], wall_height - HEAD_BELOW_CEILING_M)
    return round(sill, 3), round(head, 3)


def effective_area(width, sill, head):
    """Opening area counted for the window-to-floor ratio (the part below 0.5 m is not counted)."""
    return max(0.0, width) * max(0.0, head - max(sill, LOW_PART_EXCLUDED_BELOW_M))


def sash_layout(width, height):
    """Leaf layout from the opening: casement leaves 0.5-0.9 m, sliding leaves 0.9-1.5 m in 2 or 3 leaves, fixed transom for tall windows."""
    transom = TRANSOM_HEIGHT_M if height >= TRANSOM_MIN_WINDOW_HEIGHT_M else 0.0
    if width >= 2 * SLIDING_LEAF_M[0] - 1e-9:
        leaves = 2 if width / 2 <= SLIDING_LEAF_M[1] + 1e-9 else 3
        kind = 'sliding%d' % leaves
        kind_name = 'sliding'
    else:
        leaves = max(1, math.ceil(width / CASEMENT_LEAF_M[1] - 1e-9))
        kind = kind_name = 'casement'
    leaf_width = width / leaves
    return dict(type=kind_name, leaves=leaves, leaf_width_m=round(leaf_width, 3), transom_height_m=transom,
                openable_fraction=OPENABLE_FRACTION[kind] * (1 - transom / height if height else 1.0))


def ventilation_area(width, sill, head):
    """Openable area of a window: opening area times the openable fraction of its sash layout."""
    layout = sash_layout(width, head - sill)
    return width * (head - sill) * layout['openable_fraction']


def required_areas(kind, floor_a):
    """Minimum counted opening area (daylight) and openable area (ventilation) for a room."""
    rule = ROOM_RULES.get(kind) or {}
    daylight = floor_a * rule['daylight'] if rule.get('daylight') else 0.0
    vent = 0.0
    if rule.get('vent'):
        vent = floor_a * rule['vent']
        if rule.get('vent_abs'):
            vent = max(vent, rule['vent_abs'])
    return dict(daylight_m2=round(daylight, 4), ventilation_m2=round(vent, 4))


def target_width(kind, floor_a, depth=None, through_balcony=False, wall_height=3.0, existing_area=0.0):
    """Opening width that reaches the window-to-floor ratio with a design margin, clamped to the room kind's range.
    `existing_area` is the counted area already provided by other windows. Returns None for kinds without a width range."""
    rule = ROOM_RULES.get(kind)
    if rule is None or not rule.get('width'):
        return None
    lo, hi = rule['width']
    sill, head = vertical(kind, wall_height)
    height = head - max(sill, LOW_PART_EXCLUDED_BELOW_M)
    need = required_areas(kind, floor_a)
    margin = RATIO_DESIGN_MARGIN
    if depth is not None and depth >= DEEP_ROOM_DEPTH_FACTOR * (head - sill):
        margin = max(margin, DEEP_ROOM_MARGIN)
    if through_balcony:
        margin = max(margin, THROUGH_BALCONY_MARGIN)
    width = lo
    if need['daylight_m2']:
        width = max(width, (need['daylight_m2'] * margin - existing_area) / height)
    if need['ventilation_m2']:
        openable = sash_layout(lo, head - sill)['openable_fraction']
        width = max(width, need['ventilation_m2'] / ((head - sill) * max(openable, 0.3)))
    width = math.ceil(width * 10 - 1e-9) / 10.0
    return round(min(max(width, lo), hi), 3)


def glazing(window, wall_height=3.0, storeys=None, balcony_door=False):
    """Glass and frame parameters for one window record (needs window_interval_m, sill_height_m, head_height_m, room_type/room_id)."""
    lo, hi = window['window_interval_m']
    width = hi - lo
    sill, head = float(window['sill_height_m']), float(window['head_height_m'])
    height = head - sill
    layout = sash_layout(width, height)
    kind = kind_of(window.get('room_type'), window.get('room_id'))
    if kind == 'balcony':
        # Tall balcony glazing uses equal full-height panels near one metre.
        leaves = max(1, math.ceil(width / 1.2 - 1e-9))
        layout = dict(type='sliding', leaves=leaves, leaf_width_m=round(width/leaves, 3),
                      transom_height_m=0., openable_fraction=.5)
    pane_h = height - layout['transom_height_m']
    pane_area = layout['leaf_width_m'] * pane_h
    reasons = []
    if pane_area > SAFETY_PANE_AREA_M2:
        reasons.append('pane_area_over_1.5_m2')
    if sill < SAFETY_BOTTOM_EDGE_M:
        reasons.append('bottom_edge_below_0.5_m')
    if storeys is not None and storeys >= SAFETY_STOREYS:
        reasons.append('storey_7_or_above')
    if balcony_door:
        reasons.append('balcony_door')
    finish = (ROOM_RULES.get(kind) or {}).get('finish', 'clear')
    return dict(
        schema=RULES_VERSION, sash_type=layout['type'], leaves=layout['leaves'], leaf_width_m=layout['leaf_width_m'],
        transom_height_m=layout['transom_height_m'], frame_edge_m=FRAME_EDGE_M, mullion_m=MULLION_M,
        glass_build=GLASS_SAFETY if reasons else GLASS_STANDARD, safety_glass=bool(reasons), safety_reasons=reasons,
        glass_finish=finish, low_e=finish != 'frosted', pane_area_m2=round(pane_area, 3),
        guard_required=bool(sill < GUARD_SILL_M and kind != 'balcony' and not reasons and sill >= SAFETY_BOTTOM_EDGE_M),
    )


def room_summary(room, windows, wall_height=3.0, wall_thickness=WALL_THICKNESS_DEFAULT_M, kind=None):
    """Counted opening area, ratios and what is missing for one room (windows already filtered to this room)."""
    kind = kind or kind_of(room.get('room_type'), room.get('room_id'))
    area = floor_area(room, wall_thickness)
    counted = sum(effective_area(w['window_interval_m'][1] - w['window_interval_m'][0], float(w['sill_height_m']), float(w['head_height_m'])) for w in windows)
    vent = sum(ventilation_area(w['window_interval_m'][1] - w['window_interval_m'][0], float(w['sill_height_m']), float(w['head_height_m']))
               for w in windows)
    need = required_areas(kind, area)
    return dict(kind=kind, floor_area_m2=round(area, 3), window_count=len(windows), counted_area_m2=round(counted, 3),
                window_floor_ratio=round(counted / area, 4) if area else None, daylight_required_m2=need['daylight_m2'],
                daylight_ok=counted + 1e-6 >= need['daylight_m2'], ventilation_area_m2=round(vent, 3),
                ventilation_required_m2=need['ventilation_m2'], ventilation_ok=vent + 1e-6 >= need['ventilation_m2'])


def geometry_problems(window, room, other_openings=(), wall_height=3.0):
    """Violations of the generic opening-geometry constraints for one window on its room wall.
    `other_openings`: (lo, hi) intervals of other windows or doors on the same wall line."""
    out = []
    lo, hi = window['window_interval_m']
    x0, y0, x1, y1 = room['bounds_m']
    wall_lo, wall_hi = (y0, y1) if window['wall_orientation'] == 'V' else (x0, x1)
    if lo - wall_lo < MIN_PIER_M - 1e-6 or wall_hi - hi < MIN_PIER_M - 1e-6:
        out.append(dict(rule='window_pier_too_small', pier_m=round(min(lo - wall_lo, wall_hi - hi), 3), minimum_m=MIN_PIER_M))
    for olo, ohi in other_openings:
        gap = max(olo - hi, lo - ohi)
        if gap < MIN_OPENING_GAP_M - 1e-6:
            overlapping = min(hi, ohi) - max(lo, olo) > 1e-6
            out.append(dict(rule='openings_overlap' if overlapping else 'openings_too_close', gap_m=round(gap, 3), minimum_m=MIN_OPENING_GAP_M))
    head = float(window['head_height_m'])
    if head > wall_height - HEAD_BELOW_CEILING_M + 1e-6:
        out.append(dict(rule='window_head_too_high', head_m=head, maximum_m=round(wall_height - HEAD_BELOW_CEILING_M, 3)))
    return out


def annotate_plan(plan, storeys=None, wall_height=None):
    """Attach glazing parameters to every window record and a per-room summary to the plan. Returns the summary."""
    wall_height = float(wall_height if wall_height is not None else plan.get('wall_height_m', 3.0))
    thickness = float(plan.get('wall_thickness_m', WALL_THICKNESS_DEFAULT_M))
    rooms = {r['room_id']: r for r in plan.get('rooms', [])}
    for window in plan.get('windows', []):
        window['glazing'] = glazing(window, wall_height, storeys)
    summary = {}
    for rid, room in rooms.items():
        windows = [w for w in plan.get('windows', []) if w.get('room_id') == rid]
        summary[rid] = room_summary(room, windows, wall_height, thickness)
    plan['window_rules'] = dict(schema=RULES_VERSION, rooms=summary)
    return summary
