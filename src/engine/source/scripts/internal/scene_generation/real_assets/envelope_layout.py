"""Room as a 3-D grid, furniture as semantic envelopes, assets swapped in afterwards.

Stage 1 (procedural, no assets): every piece of furniture or appliance is a box, its *envelope*, with a meaning (bed, wardrobe, range hood,
mirror, ...). The room is a voxel grid, so wall-mounted pieces (mirror, upper cabinet, range hood, wall TV), ceiling pieces (ceiling lamp)
and pieces standing on others (TV on its cabinet, lamp on the nightstand) are placed with a real height range, not a floor footprint.
Stage 2 (replacement): an asset may replace an envelope when its semantics agree and its box fits inside the envelope. Because the asset
box lies inside the envelope, replacing envelopes by assets cannot create a collision, a blocked door, a lost clearance or a rug that only
half covers a leg: all of that was settled on the envelopes.

Conventions of this file: envelope local frame = width w across (lateral), depth d along `front`, height h. `front` is one of the four axis
unit vectors and points from the back of the piece to where a person stands; the back is flush with a wall for wall-backed pieces.

Numbers come from the rule table layout_rules.yaml (next to this file). The module defaults are its profile `current`, which is the
behaviour this file had before the table existed; a solver may be given another profile (`proposed`, the v1 rule changes).
"""
import itertools
import json
import math
import time

import numpy as np

import os
import layout_rules

RULES = layout_rules.load('current')   # module defaults; Solver / layout_room / apply_to_entities accept another profile
STEP = RULES.c('STEP')
EPS = 1e-6
FRONTS = {'S': (0, 1), 'N': (0, -1), 'W': (1, 0), 'E': (-1, 0)}   # wall -> front direction (into the room)
DOOR_KEEP_OUT_M = RULES.c('DOOR_KEEP_OUT_M')    # swing / entry strip kept free inside the room
ROBOT_RADIUS_M = RULES.c('ROBOT_RADIUS_M')      # G1 body: a passage must be at least 2 x this wide
CARRY_RADIUS_M = RULES.c('CARRY_RADIUS_M')      # carrying a 0.55 m wide load; tried first, the body radius is the fallback
WALK_TOP_M = RULES.c('WALK_TOP_M')              # furniture below this height blocks walking
DOOR_PROBE_M = RULES.c('DOOR_PROBE_M')          # a door counts as reached by the cell this far inside the room
WINDOW_TALL_KEEPOUT_M = RULES.c('WINDOW_TALL_KEEPOUT_M')


def up(value, step=STEP):
    return math.ceil(value / step - 1e-6) * step


# --------------------------------------------------------------------------------------------------- semantic priors
# mount: floor | wall | ceiling | surface (stands on `parent`) | cover (thin floor cover, occupies no volume) | inset (part of the
# parent's top, e.g. a sink or cooktop in a counter; profile `proposed` only)
# sizes: (w, d, h) options in order of preference. clearance: depth of the free strip kept in front. z0: lowest point for wall pieces.
# The priors are the `specs` of layout_rules.yaml; SPECS is the `current` profile (unchanged values).
SPECS = RULES.specs
# envelope semantics that accept an asset of another catalogue name
ACCEPTS = dict(floor_lamp={'floor_lamp', 'lamp'}, nightstand={'nightstand', 'side_table'}, side_table={'side_table'}, tv_console={'tv_console'})   # envelope semantic -> asset semantics
SEMANTIC_ALIASES = dict(table_lamp='lamp', floor_lamp='lamp', desk_lamp='lamp', media_console='tv_console', cabinet='tv_console', sink='bathroom_sink', oven='stove', cooktop='stove',
                        planter='plant', potted_plant='plant', houseplant='plant', side_table='side_table', stool='side_table')


def semantic_of(entity):
    """Semantic key of a request or manifest entity."""
    role, category, eid = entity.get('role'), entity.get('category'), entity.get('entity_id', '')
    key = entity.get('binding_semantic_key') or category or role
    if role == 'cabinet' and 'media' in eid:
        return 'tv_console'
    if role == 'cabinet' and ('counter' in eid or key == 'kitchen_counter'):
        return 'kitchen_counter'
    if role == 'cabinet' and key in ('bookcase', 'shelf') or 'reading_storage' in eid:
        return 'bookcase'
    if role == 'side_table' and 'nightstand' in eid or key == 'nightstand':
        return 'nightstand'
    if role == 'sink':
        return 'bathroom_sink' if 'kitchen' not in entity.get('room_id', '') else 'kitchen_sink'
    if role in ('oven', 'cooktop') or key == 'stove':
        return 'stove'
    semantic = SEMANTIC_ALIASES.get(key, key if key in SPECS else SEMANTIC_ALIASES.get(role, role))
    if semantic == 'lamp' and not (entity.get('supported_by_entity_id') or entity.get('support_entity_id')
                                   or (entity.get('selected_support_surface') or {}).get('parent_entity_id')):
        return 'floor_lamp'     # a lamp that stands on nothing is a floor lamp
    return semantic


def support_parent(entity):
    return (entity.get('supported_by_entity_id') or entity.get('support_entity_id')
            or (entity.get('selected_support_surface') or {}).get('parent_entity_id'))


def spec_of(rules, entity, semantic, semantic_by_id):
    """Spec of one entity: a variant of its semantic when the variant's condition holds (profile `proposed`: a cooktop supported by
    the kitchen counter is an inset of the counter, not a floor module beside it), otherwise the semantic's spec."""
    for variant in rules.variants.get(semantic, ()):
        if variant['when'] == 'supported_by_counter':
            parent = support_parent(entity)
            on_counter = bool(parent) and semantic_by_id.get(parent) == 'kitchen_counter'
            declared = ('cooktop_on_counter' in str(entity.get('layout_relation') or '')
                        and 'kitchen_counter' in semantic_by_id.values())
            if on_counter or declared:
                return variant['spec']
    return rules.specs[semantic]


def room_class(room, rules):
    """Room class as in room_audit_rules.room_class (substring of the room type)."""
    rtype = room.get('room_type') or ''
    for key, cls in rules.access['room_classes']:
        if key in rtype:
            return cls
    return None


# --------------------------------------------------------------------------------------------------- the grid
class RoomGrid:
    """Voxel grid of the room inside its walls. `occ` holds envelopes, `res` holds reserved volumes (door swing, windows, clearances)."""

    def __init__(self, inner, height, step=STEP):
        self.x0, self.y0, self.x1, self.y1 = inner
        self.height, self.step = height, step
        self.nx, self.ny, self.nz = (math.ceil((self.x1 - self.x0) / step - 1e-6), math.ceil((self.y1 - self.y0) / step - 1e-6),
                                     math.ceil(height / step - 1e-6))
        self.occ = np.zeros((self.nx, self.ny, self.nz), np.int16)
        self.res = np.zeros((self.nx, self.ny, self.nz), np.int16)
        self.ids = {}

    def owner(self, name):
        return self.ids.setdefault(name, len(self.ids) + 3)

    def _slice(self, box):
        x0, y0, z0, x1, y1, z1 = box
        s = self.step
        i0, i1 = math.floor((x0 - self.x0) / s + 1e-6), math.ceil((x1 - self.x0) / s - 1e-6)
        j0, j1 = math.floor((y0 - self.y0) / s + 1e-6), math.ceil((y1 - self.y0) / s - 1e-6)
        k0, k1 = math.floor(z0 / s + 1e-6), math.ceil(z1 / s - 1e-6)
        return (i0, i1, j0, j1, k0, k1)

    def inside(self, box):
        i0, i1, j0, j1, k0, k1 = self._slice(box)
        return i0 >= 0 and j0 >= 0 and k0 >= 0 and i1 <= self.nx and j1 <= self.ny and k1 <= self.nz

    def free(self, box, owner=None, ignore=()):
        if not self.inside(box):
            return False
        i0, i1, j0, j1, k0, k1 = self._slice(box)
        if self.occ[i0:i1, j0:j1, k0:k1].any():
            return False
        block = self.res[i0:i1, j0:j1, k0:k1]
        allowed = {0} | ({self.owner(owner)} if owner else set()) | {self.owner(n) for n in ignore}
        return bool(np.isin(block, list(allowed)).all())

    def clear_of_envelopes(self, box, name=None):
        i0, i1, j0, j1, k0, k1 = self._slice(box)
        block = self.occ[i0:i1, j0:j1, k0:k1]
        return not (block != 0).any() if name is None else bool(np.isin(block, [0, self.owner(name)]).all())

    def occupy(self, box, name):
        i0, i1, j0, j1, k0, k1 = self._slice(box)
        self.occ[i0:i1, j0:j1, k0:k1] = self.owner(name)

    def reserve(self, box, name):
        if not self.inside(box):
            box = self.clip(box)
            if box is None:
                return
        i0, i1, j0, j1, k0, k1 = self._slice(box)
        block = self.res[i0:i1, j0:j1, k0:k1]
        block[block == 0] = self.owner(name)

    def clip(self, box):
        x0, y0, z0, x1, y1, z1 = box
        box = (max(x0, self.x0), max(y0, self.y0), max(z0, 0.), min(x1, self.x1), min(y1, self.y1), min(z1, self.height))
        return box if box[3] > box[0] and box[4] > box[1] and box[5] > box[2] else None

    def release(self, name):
        oid = self.owner(name)
        self.occ[self.occ == oid] = 0
        self.res[self.res == oid] = 0


class Envelope:
    def __init__(self, entity_id, semantic, mount, dims, center, front, z0, parent=None):
        self.entity_id, self.semantic, self.mount = entity_id, semantic, mount
        self.w, self.d, self.h = dims
        self.center, self.front, self.z0, self.parent = tuple(center), tuple(front), z0, parent
        self.neighbor = None    # (anchor entity id, +1/-1 side of the anchor along its lateral axis) for pieces placed beside another
        self.attached_to = None   # entity id of the table a chair belongs to

    def rect(self):
        fx, fy = self.front
        sx, sy = (self.d, self.w) if fx else (self.w, self.d)
        return (self.center[0] - sx / 2, self.center[1] - sy / 2, self.center[0] + sx / 2, self.center[1] + sy / 2)

    def box(self):
        x0, y0, x1, y1 = self.rect()
        return (x0, y0, self.z0, x1, y1, self.z0 + self.h)

    @property
    def lateral(self):
        return (-self.front[1], self.front[0])

    def to_json(self):
        return dict(entity_id=self.entity_id, semantic=self.semantic, mount=self.mount, size_m=[self.w, self.d, self.h],
                    center_xy_m=list(self.center), front=list(self.front), z0_m=self.z0, box_m=list(self.box()), parent=self.parent)


# --------------------------------------------------------------------------------------------------- pose generators
def wall_poses(grid, w, d, step=STEP):
    """Poses with the back flush on a wall, sliding along it."""
    out = []
    for side, front in FRONTS.items():
        fx, fy = front
        sx, sy = (d, w) if fx else (w, d)
        if side in 'SN':
            y = grid.y0 + sy / 2 if side == 'S' else grid.y1 - sy / 2
            x = grid.x0 + sx / 2
            while x <= grid.x1 - sx / 2 + 1e-6:
                out.append(((round(x, 4), round(y, 4)), front))
                x += step * 2
        else:
            x = grid.x0 + sx / 2 if side == 'W' else grid.x1 - sx / 2
            y = grid.y0 + sy / 2
            while y <= grid.y1 - sy / 2 + 1e-6:
                out.append(((round(x, 4), round(y, 4)), front))
                y += step * 2
    return out


def interior_poses(grid, w, d, step=0.2):
    out = []
    for front in FRONTS.values():
        sx, sy = (d, w) if front[0] else (w, d)
        x = grid.x0 + sx / 2
        while x <= grid.x1 - sx / 2 + 1e-6:
            y = grid.y0 + sy / 2
            while y <= grid.y1 - sy / 2 + 1e-6:
                out.append(((round(x, 4), round(y, 4)), front))
                y += step
            x += step
    return out


def corner_poses(grid, w, d):
    out = []
    for front in FRONTS.values():
        sx, sy = (d, w) if front[0] else (w, d)
        for cx in (grid.x0 + sx / 2, grid.x1 - sx / 2):
            for cy in (grid.y0 + sy / 2, grid.y1 - sy / 2):
                out.append(((round(cx, 4), round(cy, 4)), front))
    return out


class Solver:
    def __init__(self, room, plan, entities, node_budget=40000, step=STEP, relations=None, pool_sizes=None, radius=ROBOT_RADIUS_M,
                 rules=None, access_width=None, native_size_overrides=None):
        self.rules = rules or RULES
        self.specs = self.rules.specs
        self.room, self.plan = room, plan
        x0, y0, x1, y1 = room['bounds_m']
        half = float(plan.get('wall_thickness_m', .2)) / 2
        self.inner = (x0 + half, y0 + half, x1 - half, y1 - half)
        self.height = float(plan.get('wall_height_m', 2.8))
        self.grid = RoomGrid(self.inner, self.height, step)
        self.entities = entities
        self.placed = {}
        self.nodes = 0
        self.node_budget = node_budget
        self.failure = None
        self.parent_of = {e['entity_id']: support_parent(e) for e in entities}
        self.semantic_by_id = {e['entity_id']: semantic_of(e) for e in entities}
        self.spec_by_id = {e['entity_id']: spec_of(self.rules, e, s, self.semantic_by_id)
                           for e in entities for s in [self.semantic_by_id[e['entity_id']]] if s in self.specs}
        self.relations = relations or {}
        self.pool_sizes = pool_sizes or {}
        self.native_size_overrides = native_size_overrides or {}
        self.check_passage = True
        self.radius = radius
        self.access_width = access_width   # GEN-07/GEN-08 path width of the access check (None: no check, profile current)
        self._ranks = {}                   # (chair semantic, table id) -> pose rank of the last chair placed (identical_chairs_symmetry)
        self.openings = self._openings()
        self.portals = self._door_portals()
        self.access_points = self._access_points() if access_width else []
        self._reserve_openings(half)

    def spec(self, eid, semantic):
        return self.spec_by_id.get(eid) or self.specs[semantic]

    def _openings(self):
        """Doors of the plan, plus (feature open_connections_as_portals, GEN-04) the open connections of the topology, which are
        entrances of the room as well: they get a portal and a keep-out strip like a door."""
        doors = list(self.plan.get('doors', []))
        if self.rules.feature('open_connections_as_portals'):
            rid = self.room['room_id']
            for a in self.plan.get('topology_adjacencies') or []:
                if not (a.get('open_connection') and a.get('open_interval_m') and rid in a.get('room_ids', []) and 'wall_line_m' in a):
                    continue
                lo, hi = a['open_interval_m']
                doors.append(dict(room_ids=list(a['room_ids']), wall_orientation=a.get('wall_orientation'), wall_line_m=a['wall_line_m'],
                                  door_interval_m=[lo, hi], door_width_m=float(a.get('clear_width_m') or hi - lo), open_connection=True))
        return doors

    def _reserve_openings(self, half):
        g, rid = self.grid, self.room['room_id']
        x0, y0, x1, y1 = self.room['bounds_m']
        top = self.rules.c('DOOR_ZONE_TOP_M')
        keep = self.rules.c('DOOR_KEEP_OUT_M')
        for door in self.openings:
            if rid not in door.get('room_ids', []) or not door.get('door_interval_m'):
                continue
            lo, hi = door['door_interval_m']
            width = min(float(door.get('door_width_m', hi - lo)),
                        self.rules.access['open_connection_keep_out_m'] if door.get('open_connection') else keep)
            if width <= 0:
                continue
            line = door['wall_line_m']
            if door.get('wall_orientation') == 'V':
                low = abs(line - x0) < abs(line - x1)
                box = (g.x0, lo, 0., g.x0 + width, hi, top) if low else (g.x1 - width, lo, 0., g.x1, hi, top)
            else:
                low = abs(line - y0) < abs(line - y1)
                box = (lo, g.y0, 0., hi, g.y0 + width, top) if low else (lo, g.y1 - width, 0., hi, g.y1, top)
            g.reserve(box, 'door')
        depth, margin = self.rules.c('WINDOW_ZONE_DEPTH_M'), self.rules.c('WINDOW_SILL_MARGIN_M')
        tall_depth = max(depth, self.rules.c('WINDOW_TALL_KEEPOUT_M'))
        if os.environ.get('RHG_WINDOW_KEEPOUT_LEGACY') == '1':   # A/B switch: pre-029 window zone
            tall_depth = depth
        for win in self.plan.get('windows', []):
            if win.get('room_id') != rid:
                continue
            lo, hi = win['window_interval_m']
            sill, head = float(win.get('sill_height_m', .9)) + margin, float(win.get('head_height_m', 2.4))
            line = win['wall_line_m']
            if win.get('wall_orientation') == 'V':
                low = abs(line - x0) < abs(line - x1)
                box = (g.x0, lo, sill, g.x0 + tall_depth, hi, head) if low else (g.x1 - tall_depth, lo, sill, g.x1, hi, head)
            else:
                low = abs(line - y0) < abs(line - y1)
                box = (lo, g.y0, sill, hi, g.y0 + tall_depth, head) if low else (lo, g.y1 - tall_depth, sill, hi, g.y1, head)
            g.reserve(box, 'window')

    def size_options(self, spec, semantic, eid=None):
        """Preferred sizes in order. With a candidate pool, keep only the sizes some pooled asset can fill, so the envelope is never emptier
        than min_fill. A pooled asset larger than every prior (up to 1.3x) adds an envelope of its own size as a last option: the piece can
        still be placed when the room has the space, and a room that cannot host it fails here, before any search on real assets."""
        forced = self.native_size_overrides.get(eid) if eid is not None else None
        if forced is not None:
            return list(dict.fromkeys(
                (round(up(float(size[0]) + 0.02), 4),
                 round(up(float(size[1]) + 0.02), 4),
                 round(float(size[2]) + 0.02, 4))
                for size in forced))
        pool = self.pool_sizes.get(semantic)
        if not pool:
            return spec['sizes']
        floor = spec.get('min_fill', 0.45)
        kept = [s for s in spec['sizes'] if any(a[0] <= s[0] + .01 and a[1] <= s[1] + .01 and a[2] <= s[2] + .01 and a[0] * a[1] >= floor * s[0] * s[1] for a in pool)]
        cap = [max(s[i] for s in spec['sizes']) * 1.3 for i in range(3)]
        extra = set()
        for a in pool:
            if not any(a[0] <= s[0] + .01 and a[1] <= s[1] + .01 and a[2] <= s[2] + .01 for s in spec['sizes']) and all(a[i] <= cap[i] for i in range(3)):
                extra.add((round(up(a[0] + 0.02), 4), round(up(a[1] + 0.02), 4), round(a[2] + 0.02, 4)))
        return kept + sorted(extra, key=lambda s: s[0] * s[1]) or spec['sizes']

    def _door_portals(self):
        """For every door of this room: its wall side, the span of cells along the wall a body can pass, and the cell just inside it."""
        g, rid = self.grid, self.room['room_id']
        x0, y0, x1, y1 = self.room['bounds_m']
        rc = math.ceil(self.radius / g.step - 1e-6)
        out = []
        # door-to-door passage: doors only, unless open_connections_in_passage (the access check always uses every entrance)
        for door in (self.openings if self.rules.feature('open_connections_in_passage') else self.plan.get('doors', [])):
            if rid not in door.get('room_ids', []) or not door.get('door_interval_m'):
                continue
            lo, hi = door['door_interval_m']
            line = door['wall_line_m']
            vertical = door.get('wall_orientation') == 'V'
            low = abs(line - (x0 if vertical else y0)) < abs(line - (x1 if vertical else y1))
            origin = g.y0 if vertical else g.x0
            span = (max(0, math.ceil((lo + self.radius - origin) / g.step - 1e-6)), math.floor((hi - self.radius - origin) / g.step + 1e-6))
            mid = int((((lo + hi) / 2) - origin) / g.step)
            depth = int(self.rules.c('DOOR_PROBE_M') / g.step)
            if vertical:
                cell = (depth if low else g.nx - 1 - depth, mid)
            else:
                cell = (mid, depth if low else g.ny - 1 - depth)
            out.append(dict(vertical=vertical, low=low, span=span, cell=cell, rc=rc))
        return out

    def _access_points(self):
        """Entry point of every entrance, as in room_audit_rules.door_points: door middle, entry_probe_m inside the inner wall face."""
        g, rid = self.grid, self.room['room_id']
        x0, y0, x1, y1 = self.room['bounds_m']
        off = self.rules.access['entry_probe_m']
        pts = []
        for door in self.openings:
            if rid not in door.get('room_ids', []) or not door.get('door_interval_m'):
                continue
            mid = sum(door['door_interval_m']) / 2
            line = door['wall_line_m']
            if door.get('wall_orientation') == 'V':
                pts.append((g.x0 + off if abs(line - x0) < abs(line - x1) else g.x1 - off, mid))
            else:
                pts.append((mid, g.y0 + off if abs(line - y0) < abs(line - y1) else g.y1 - off))
        return pts

    def access_targets(self, env):
        """Points a person stands on to use `env` (room_audit_rules._target_points): front edge + target_probe_m; a bed from either long side."""
        fx, fy = env.front
        cx, cy = env.center
        probe = self.rules.access['target_probe_m']
        if env.semantic == 'bed':
            nx, ny = -fy, fx
            return [(cx + s * nx * (env.w / 2 + probe), cy + s * ny * (env.w / 2 + probe)) for s in (1, -1)]
        return [(cx + fx * (env.d / 2 + probe), cy + fy * (env.d / 2 + probe))]

    def _centres(self):
        if getattr(self, '_xy', None) is None:
            g = self.grid
            self._xy = (g.x0 + (np.arange(g.nx) + 0.5) * g.step, g.y0 + (np.arange(g.ny) + 0.5) * g.step)
        return self._xy

    def _near(self, mask, px, py, radius):
        """True when some cell of `mask` has its centre within `radius` of (px, py)."""
        g = self.grid
        xs, ys = self._centres()
        i0, i1 = max(0, int((px - radius - g.x0) / g.step) - 1), min(g.nx, int((px + radius - g.x0) / g.step) + 2)
        j0, j1 = max(0, int((py - radius - g.y0) / g.step) - 1), min(g.ny, int((py + radius - g.y0) / g.step) + 2)
        if i0 >= i1 or j0 >= j1:
            return False
        dx = (xs[i0:i1] - px)[:, None]
        dy = (ys[j0:j1] - py)[None, :]
        return bool((mask[i0:i1, j0:j1] & (dx * dx + dy * dy <= radius * radius)).any())

    def access_ok(self, new=None):
        """GEN-07/GEN-08 (feature access_reachability): the room audit's rule_circulation on the grid. Some entrance opens onto a free path
        `access_width` wide, and the use point of every reachable floor piece lies on such a path (within half the width + slack).
        Free space = floor minus pieces reaching into the walking band (chairs excluded: they are pushed aside), eroded by half the width.
        `new` is the piece just put on the grid and not yet in `placed`."""
        if not self.access_width or not self.check_passage or not self.access_points:
            return True
        from scipy import ndimage
        g, acc = self.grid, self.rules.access
        s = g.step
        k1 = min(g.nz, math.ceil(self.rules.c('WALK_TOP_M') / s - 1e-6))
        band = g.occ[:, :, 1:k1]
        blocked = band != 0
        chairs = [g.ids[eid] for eid, sem in self.semantic_by_id.items() if sem in acc['not_blocking'] and eid in g.ids]
        if chairs:
            blocked &= ~np.isin(band, chairs)
        blocked = blocked.any(axis=2)
        r = self.access_width / 2
        limit = (r / s + 0.5) ** 2           # a free cell centre keeps r from the faces of every blocked cell
        reach = int(math.ceil(r / s + 0.5))
        if getattr(self, '_disk_key', None) != reach:
            ax = np.arange(-reach, reach + 1)
            self._disk = (ax[:, None] ** 2 + ax[None, :] ** 2) < limit
            self._disk_key = reach
        grown = ndimage.binary_dilation(blocked, structure=self._disk) if blocked.any() else blocked
        wall = max(0, math.ceil(r / s - 0.5 - 1e-9))   # cell centres closer than r to the inner wall face
        if wall:
            grown[:wall, :] = True
            grown[g.nx - wall:, :] = True
            grown[:, :wall] = True
            grown[:, g.ny - wall:] = True
        labels, _ = ndimage.label(~grown)      # 4-connected components of the eroded free space
        xs, ys = self._centres()
        entry = set()
        reach_m = acc['door_reach_m']
        for px, py in self.access_points:
            i0, i1 = max(0, int((px - reach_m - g.x0) / s) - 1), min(g.nx, int((px + reach_m - g.x0) / s) + 2)
            j0, j1 = max(0, int((py - reach_m - g.y0) / s) - 1), min(g.ny, int((py + reach_m - g.y0) / s) + 2)
            if i0 < i1 and j0 < j1:
                dx = (xs[i0:i1] - px)[:, None]
                dy = (ys[j0:j1] - py)[None, :]
                window = labels[i0:i1, j0:j1]
                entry |= set(np.unique(window[(window > 0) & (dx * dx + dy * dy <= reach_m * reach_m)]).tolist())
        if not entry:
            return False                      # door_entry_blocked
        seen = np.isin(labels, list(entry))
        near = r + acc['target_slack_m']
        ix0, iy0, ix1, iy1 = self.inner
        reachable = set(acc['reachable'])
        pieces = [env for key, env in self.placed.items() if key == env.entity_id] + ([new] if new is not None else [])
        for env in pieces:
            if env.mount != 'floor' or env.semantic not in reachable or env.z0 > 0.05:
                continue
            targets = [(tx, ty) for tx, ty in self.access_targets(env) if ix0 + .05 < tx < ix1 - .05 and iy0 + .05 < ty < iy1 - .05]
            if targets and not any(self._near(seen, tx, ty, near) for tx, ty in targets):
                return False
        return True

    def inset_poses(self, eid, parent, w, d):
        """Centres of an inset (sink or cooktop in a counter): back flush with the parent's back, slid along the parent. Poses that keep
        the preferred prep counter from a sibling inset come first, then wider gaps, then the middle of the counter."""
        w_, d_ = min(w, up(parent.w)), min(d, up(parent.d))
        fx, fy = parent.front
        lx, ly = parent.lateral
        back = (parent.center[0] - fx * parent.d / 2, parent.center[1] - fy * parent.d / 2)
        base = (back[0] + fx * d_ / 2, back[1] + fy * d_ / 2)
        span = max(0.0, (parent.w - w_) / 2)
        step = float(self.rules.inset.get('lateral_step_m', 0.1))
        n = int(math.floor(span / step + 1e-6))
        offsets = sorted({round(k * step, 4) for k in range(-n, n + 1)} | {round(-span, 4), round(span, 4)})
        siblings = [e for k, e in self.placed.items() if k == e.entity_id and e.mount == 'inset' and e.parent == parent.entity_id and k != eid]
        prep = float(self.rules.inset.get('prep_counter_min_m', 0.6))
        semantic = self.semantic_by_id.get(eid)
        window_id = self.grid.ids.get('window')
        z0 = parent.z0 + parent.h

        def under_window(cx, cy):
            if window_id is None:
                return False
            sx, sy = (d_, w_) if fx else (w_, d_)
            i0, i1, j0, j1, _, _ = self.grid._slice((cx - sx / 2, cy - sy / 2, 0., cx + sx / 2, cy + sy / 2, 1.))
            return bool((self.grid.res[max(0, i0):i1, max(0, j0):j1, :] == window_id).any())

        def key(t):
            cx, cy = base[0] + lx * t, base[1] + ly * t
            gaps = [abs((cx - o.center[0]) * lx + (cy - o.center[1]) * ly) - (w_ + o.w) / 2 for o in siblings]
            gap = min(gaps) if gaps else None
            win = under_window(cx, cy)
            window_pref = int(win) if semantic == 'stove' else int(not win) if semantic == 'kitchen_sink' else 0   # KIT-07 / KIT-08
            return (0 if gap is None or gap >= prep - 1e-9 else 1, window_pref, -(gap or 0.0), abs(t), t)
        for t in sorted(offsets, key=key):
            yield (round(base[0] + lx * t, 4), round(base[1] + ly * t, 4)), w_, d_

    def passable(self):
        """True when every door of the room can be reached from every other door by a body of ROBOT_RADIUS_M walking on the floor grid.
        Furniture that reaches into the walking band blocks (grown by the body radius), and so does a strip of one body radius along the
        walls except in front of the doors."""
        if not self.check_passage or len(self.portals) < 2:
            return True
        g = self.grid
        k0, k1 = 1, min(g.nz, math.ceil(WALK_TOP_M / g.step - 1e-6))
        blocked = (g.occ[:, :, k0:k1] != 0).any(axis=2)
        rc = self.portals[0]['rc']
        grown = blocked.copy()
        for dx in range(-rc, rc + 1):
            for dy in range(-rc, rc + 1):
                if dx * dx + dy * dy <= rc * rc and (dx or dy):
                    xs0, xs1 = max(0, -dx), g.nx - max(0, dx)
                    ys0, ys1 = max(0, -dy), g.ny - max(0, dy)
                    grown[xs0 + dx:xs1 + dx, ys0 + dy:ys1 + dy] |= blocked[xs0:xs1, ys0:ys1]
        band = np.zeros_like(grown)
        band[:rc, :] = True
        band[g.nx - rc:, :] = True
        band[:, :rc] = True
        band[:, g.ny - rc:] = True
        for portal in self.portals:
            a, b = portal['span']
            if a > b:
                continue
            if portal['vertical']:
                band[slice(0, rc) if portal['low'] else slice(g.nx - rc, g.nx), a:b + 1] = False
            else:
                band[a:b + 1, slice(0, rc) if portal['low'] else slice(g.ny - rc, g.ny)] = False
        grown |= band
        cells = [p['cell'] for p in self.portals]
        for i, j in cells:
            if not (0 <= i < g.nx and 0 <= j < g.ny) or grown[i, j]:
                return False
        seen = np.zeros_like(grown)
        stack = [cells[0]]
        seen[cells[0]] = True
        while stack:
            i, j = stack.pop()
            for ni, nj in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if 0 <= ni < g.nx and 0 <= nj < g.ny and not grown[ni, nj] and not seen[ni, nj]:
                    seen[ni, nj] = True
                    stack.append((ni, nj))
        return all(seen[c] for c in cells)

    # ---- candidate poses of one piece
    def candidates(self, spec, eid, semantic):
        g = self.grid
        for size in self.size_options(spec, semantic, eid):
            w, d, h = (up(size[0]), up(size[1]), size[2])
            mount = spec['mount']
            if mount == 'ceiling':
                for (c, f) in [(((g.x0 + g.x1) / 2, (g.y0 + g.y1) / 2), (0, 1))]:
                    yield size, Envelope(eid, semantic, mount, (w, d, h), c, f, self.height - h)
                continue
            if mount == 'cover':
                continue
            if mount == 'inset':
                parent = self.placed.get(self.parent_of.get(eid) or spec['parent']) or self.placed.get(spec['parent'])
                if parent is not None:
                    for c, wi, di in self.inset_poses(eid, parent, w, d):
                        yield size, Envelope(eid, semantic, mount, (wi, di, h), c, parent.front, parent.z0 + parent.h, parent.entity_id)
                continue
            if mount == 'surface':
                parent = self.placed.get(self.parent_of.get(eid) or spec['parent']) or self.placed.get(spec['parent'])
                if parent is not None:
                    yield size, Envelope(eid, semantic, mount, (min(w, up(parent.w)), min(d, up(parent.d)), h), parent.center, parent.front,
                                         parent.z0 + parent.h, parent.entity_id)
                continue
            if mount == 'wall' and spec.get('above'):
                target = self.placed.get(spec['above'])
                if target is None:
                    continue
                fx, fy = target.front
                depth = d
                back = (target.center[0] - fx * target.d / 2, target.center[1] - fy * target.d / 2)
                c = (back[0] + fx * depth / 2, back[1] + fy * depth / 2)
                slide = spec.get('slide')
                if not slide:
                    yield size, Envelope(eid, semantic, mount, (w, d, h), c, target.front, spec['z0'], target.entity_id)
                    continue
                # KIT-10: a wall cabinet may sit anywhere along its counter (ends overhanging at most `overhang`), so it can make room
                # for a range hood; centred poses first
                lx, ly = target.lateral
                span = (target.w - w) / 2 + float(spec.get('overhang', 0.05))
                if span < -1e-9:
                    continue
                n = int(math.floor(span / slide + 1e-6))
                offsets = sorted({round(k * slide, 4) for k in range(-n, n + 1)} | {round(-span, 4), round(span, 4)}, key=lambda t: (abs(t), t))
                for t in offsets:
                    yield size, Envelope(eid, semantic, mount, (w, d, h), (round(c[0] + lx * t, 4), round(c[1] + ly * t, 4)), target.front,
                                         spec['z0'], target.entity_id)
                continue
            poses = []
            if spec.get('in_front_of'):
                anchor = self.placed.get(spec['in_front_of'])
                if anchor is not None:
                    fx, fy = anchor.front
                    gaps = (spec['gap'][0], sum(spec['gap']) / 2, spec['gap'][1])
                    rel = self.relations.get(eid)
                    if rel and rel[0] == anchor.entity_id:    # task contract: centre-to-centre distance
                        lo, hi = rel[1] - anchor.d / 2 - d / 2, rel[2] - anchor.d / 2 - d / 2
                        gaps = tuple(g for g in (max(lo, 0.25), (max(lo, 0.25) + hi) / 2, hi) if g >= 0.25) or gaps
                    for gap in gaps:
                        reach = anchor.d / 2 + gap + d / 2
                        poses.append(((anchor.center[0] + fx * reach, anchor.center[1] + fy * reach), (-fx, -fy)))
                        # coffee table keeps the sofa's orientation: its front points to the sofa
            elif spec.get('beside'):
                anchor = self.placed.get(spec['beside'])
                if anchor is not None:
                    lx, ly = anchor.lateral
                    for gap in (0.04, 0.08):
                        for sign in (1, -1):
                            reach = anchor.w / 2 + gap + w / 2
                            back = (anchor.d - d) / 2    # backs stay on the same wall plane
                            poses.append(((anchor.center[0] + sign * lx * reach - anchor.front[0] * back,
                                           anchor.center[1] + sign * ly * reach - anchor.front[1] * back), anchor.front))
            elif spec.get('around'):
                keys = [spec['around']] if isinstance(spec['around'], str) else spec['around']
                poses = []
                for key in keys:
                    poses += self.around_poses(key, w, d)
            else:
                wall = spec.get('wall', 'none')
                if wall in ('back', 'optional'):
                    poses += wall_poses(g, w, d)
                if wall in ('optional', 'none'):
                    poses += interior_poses(g, w, d, self.rules.c('INTERIOR_POSE_STEP_M'))
                if wall == 'corner':
                    poses += corner_poses(g, w, d)
            for c, f in self.order(spec, poses, w, d, semantic):
                yield size, Envelope(eid, semantic, spec['mount'], (w, d, h), c, f, 0.0)

    def around_poses(self, table_key, w, d):
        table = self.placed.get(table_key)
        if table is None:
            return []
        out, fx, fy = [], *table.front
        lx, ly = table.lateral
        gap = 0.0
        for k in range(-1, 2, 2):    # the two long edges
            for t in (-0.55, 0.0, 0.55):
                c = (table.center[0] + k * lx * (table.w / 2 + d / 2 + gap) + fx * t * table.d, table.center[1] + k * ly * (table.w / 2 + d / 2 + gap) + fy * t * table.d)
                out.append((c, (-k * lx, -k * ly)))
        for k in range(-1, 2, 2):    # the short edges
            c = (table.center[0] + k * fx * (table.d / 2 + d / 2 + gap), table.center[1] + k * fy * (table.d / 2 + d / 2 + gap))
            out.append((c, (-k * fx, -k * fy)))
        return out

    def order(self, spec, poses, w, d, semantic=None):
        """Prefer: relation satisfied, wall-backed, near corners; deterministic."""
        target = self.placed.get(spec.get('faces')) if spec.get('faces') else None
        bathroom_config=next((e['_bathroom_layout'] for e in self.entities if e.get('_bathroom_layout') is not None),None)

        def cost(item):
            (cx, cy), front = item
            value = 0.0
            if target is not None:
                dx, dy = target.center[0] - cx, target.center[1] - cy
                dist = math.hypot(dx, dy) or 1e-9
                facing = (dx * front[0] + dy * front[1]) / dist
                if facing < 0.9 or not (spec['face_range'][0] <= dist <= spec['face_range'][1]):
                    return None
                lateral = abs(dx * -front[1] + dy * front[0])
                if lateral > 0.4:
                    return None
                value += (1 - facing) * 5 + lateral
            if any(e.get('_adaptive_relations') for e in self.entities):
                from adaptive_relations import penalty
                def row(env):
                    return dict(entity_id=env.entity_id,role=env.semantic,room_id=self.room['room_id'],center_xy_m=list(env.center),front=env.front,rect=env.rect())
                current=Envelope('_adaptive',semantic,'floor',(w,d,1.),(cx,cy),front,0.)
                value+=penalty(row(current),{k:row(v) for k,v in self.placed.items()},self.inner,lambda p:p['rect'],lambda p:p['front'],self.plan)
            if bathroom_config is not None:
                from bathroom_relations import evaluate as bathroom_evaluate
                def bath_row(env):
                    return dict(entity_id=env.entity_id,role=env.semantic,room_id=self.room['room_id'],
                                center_xy_m=list(env.center),front=env.front,rect=env.rect(),base_z_m=env.z0)
                current=Envelope('_bathroom',semantic,'floor',(w,d,1.),(cx,cy),front,0.)
                result=bathroom_evaluate([bath_row(v) for v in self.placed.values()]+[bath_row(current)],
                    self.room['room_id'],self.plan,self.inner,lambda p:p['rect'],lambda p:p['front'],bathroom_config)
                value+=sum(result['terms'].values())
            x0, y0, x1, y1 = self.inner
            walls = min(abs(cx - x0), abs(cx - x1), abs(cy - y0), abs(cy - y1))
            if spec.get('centered'):
                mx, my = (x0 + x1) / 2, (y0 + y1) / 2
                return value + math.hypot(cx - mx, cy - my) + (cx + 2 * cy) * 1e-3
            return value + walls * 0.1 + (cx + 2 * cy) * 1e-3
        scored = [(cost(p), i, p) for i, p in enumerate(poses)]
        return [p for c, i, p in sorted((s for s in scored if s[0] is not None), key=lambda s: (s[0], s[1]))]

    # ---- extra volumes a placed piece keeps free
    def clearance_boxes(self, spec, e):
        boxes = []
        x0, y0, x1, y1 = e.rect()
        fx, fy = e.front
        depth = spec.get('clearance', 0.0)
        top = self.rules.c('CLEARANCE_TOP_M')
        if depth:
            if fx > 0:
                boxes.append((x1, y0, 0., x1 + depth, y1, top))
            elif fx < 0:
                boxes.append((x0 - depth, y0, 0., x0, y1, top))
            elif fy > 0:
                boxes.append((x0, y1, 0., x1, y1 + depth, top))
            else:
                boxes.append((x0, y0 - depth, 0., x1, y0, top))
        return boxes

    def compact_fridge_window_exception(self, semantic, env):
        """Keep the compact-kitchen refrigerator exception aligned with the native search."""
        config = self.plan.get('_compact_kitchen') or {}
        if semantic != 'refrigerator' or not isinstance(config, dict) or config.get('level') != 3:
            return False
        if self.room['room_id'] not in (config.get('room_ids') or []):
            return False
        box = env.rect()
        for window in self.plan.get('windows', []):
            if window.get('room_id') != self.room['room_id']:
                continue
            axis = 0 if window.get('wall_orientation') == 'H' else 1
            lo, hi = window.get('window_interval_m', (0., 0.))
            overlap = min(hi, box[axis + 2]) - max(lo, box[axis])
            if overlap <= .001:
                continue
            visible = max(float(hi) - float(lo), 1e-9)
            if overlap <= visible / 3. + 1e-9:
                return True
        return False

    def side_access(self, spec, e):
        """A bed keeps one long side open along its foot (the head end is left to the bedside table)."""
        need = spec.get('side_access')
        if not need:
            return []
        x0, y0, x1, y1 = e.rect()
        fx, fy = e.front
        options = []
        span = e.d * self.rules.c('BED_ACCESS_SPAN')
        top = self.rules.c('BED_ACCESS_TOP_M')
        if fx:    # long axis along x, sides at y0/y1
            xa, xb = (x1 - span, x1) if fx > 0 else (x0, x0 + span)
            options = [(xa, y1, 0., xb, y1 + need, top), (xa, y0 - need, 0., xb, y0, top)]
        else:
            ya, yb = (y1 - span, y1) if fy > 0 else (y0, y0 + span)
            options = [(x1, ya, 0., x1 + need, yb, top), (x0 - need, ya, 0., x0, yb, top)]
        for box in options:
            if self.grid.inside(box) and self.grid.clear_of_envelopes(box):
                return [box]
        return None

    # ---- depth-first search over the pieces
    def solve(self, order):
        self.order_list = order
        return self._dfs(0)

    def _dfs(self, i):
        if i == len(self.order_list):
            return True
        eid, semantic = self.order_list[i]
        spec = self.spec(eid, semantic)
        if spec['mount'] == 'cover':
            return self._cover(i, eid, semantic, spec)
        group, floor_rank = None, -1
        if spec.get('around') and self.rules.feature('identical_chairs_symmetry'):
            keys = [spec['around']] if isinstance(spec['around'], str) else spec['around']
            table = next((self.placed[k].entity_id for k in keys if k in self.placed), None)
            group = (semantic, table)
            floor_rank = self._ranks.get(group, -1)
        for rank, (size, env) in enumerate(self.candidates(spec, eid, semantic)):
            if group is not None and rank <= floor_rank:
                continue    # the same set of poses was already tried with the chairs in another order
            self.nodes += 1
            if self.nodes > self.node_budget:
                self.failure = 'node_budget_exhausted'
                return False
            ignore = ('window',) if semantic == 'shower' else ()    # a shower cabin may stand under a high bathroom window (sill 1.5 m)
            if self.compact_fridge_window_exception(semantic, env):
                ignore = ignore + ('window',)
            if spec['mount'] == 'inset':
                ignore = ('window',)    # an inset is part of the counter top, which may run under a window
            if spec.get('around'):
                keys = [spec['around']] if isinstance(spec['around'], str) else spec['around']
                ignore = ignore + tuple(self.placed[k].entity_id for k in keys if k in self.placed)
            if not self.grid.free(env.box(), owner=eid, ignore=ignore):
                continue
            extra = [] if spec['mount'] != 'floor' else self.clearance_boxes(spec, env)
            if any(not self.grid.inside(b) or not self.grid.clear_of_envelopes(b, eid) for b in extra):
                continue
            access = self.side_access(spec, env)
            if access is None:
                continue
            self.grid.occupy(env.box(), eid)
            if spec['mount'] == 'floor' and (not self.passable() or not self.access_ok(env)):
                self.grid.release(eid)
                continue
            for b in extra + access:
                self.grid.reserve(b, eid)
            self.placed[semantic if semantic not in self.placed else eid] = env
            self.placed[eid] = env
            if group is not None:
                self._ranks[group] = rank
            if self._dfs(i + 1):
                return True
            if group is not None:
                self._ranks[group] = floor_rank
            self.placed.pop(eid, None)
            if self.placed.get(semantic) is env:
                self.placed.pop(semantic)
            self.grid.release(eid)
        if self.failure is None:
            self.failure = 'no_pose_for_' + eid
        return False

    def _cover(self, i, eid, semantic, spec):
        """A rug lies under its anchor and never half-covers another envelope: each is fully on it or fully off it."""
        anchor = self.placed.get(spec['under'])
        floor_items = [e for k, e in self.placed.items() if k == e.entity_id and e.mount == 'floor']
        candidates = []
        if anchor is not None:
            ax = anchor.center
            for size in spec['sizes']:
                w, d = up(size[0]), up(size[1])
                for front in (anchor.front, (anchor.lateral)):
                    sx, sy = (d, w) if front[0] else (w, d)
                    for dx in (0.0, 0.3, -0.3):
                        for dy in (0.0, 0.3, -0.3):
                            rect = (ax[0] + dx - sx / 2, ax[1] + dy - sy / 2, ax[0] + dx + sx / 2, ax[1] + dy + sy / 2)
                            candidates.append((size, front, (ax[0] + dx, ax[1] + dy), rect))
        for size, front, centre, rect in candidates:
            self.nodes += 1
            x0, y0, x1, y1 = self.inner
            if rect[0] < x0 or rect[1] < y0 or rect[2] > x1 or rect[3] > y1:
                continue
            ok = True
            for e in floor_items:
                ex0, ey0, ex1, ey1 = e.rect()
                inter = not (ex1 <= rect[0] + EPS or ex0 >= rect[2] - EPS or ey1 <= rect[1] + EPS or ey0 >= rect[3] - EPS)
                contained = ex0 >= rect[0] - EPS and ey0 >= rect[1] - EPS and ex1 <= rect[2] + EPS and ey1 <= rect[3] + EPS
                if inter and not contained:
                    ok = False
                    break
            if ok and anchor is not None:
                ax0, ay0, ax1, ay1 = anchor.rect()
                ok = ax0 >= rect[0] and ay0 >= rect[1] and ax1 <= rect[2] and ay1 <= rect[3]
            if ok:
                env = Envelope(eid, semantic, 'cover', (up(size[0]), up(size[1]), size[2]), centre, front, 0.0)
                self.placed[eid] = env
                if self._dfs(i + 1):
                    return True
                self.placed.pop(eid, None)
        return self._dfs(i + 1)    # the rug is optional: no fitting pose means no rug


def plan_order(entities, rules=None):
    """(entity_id, semantic) in placement order: anchors first, then pieces that depend on them. A dependent piece (something standing on
    another, in it, beside it, in front of it, around it) is placed right after its anchor, so a pose of the anchor that leaves no room
    for it is dropped at once instead of after the search has moved on to unrelated pieces."""
    rules = rules or RULES
    all_semantics = {e['entity_id']: semantic_of(e) for e in entities}
    rows, semantic_by_id, spec_by_id = [], {}, {}
    for e in entities:
        s = all_semantics[e['entity_id']]
        if s in rules.specs:
            spec_by_id[e['entity_id']] = spec_of(rules, e, s, all_semantics)
            rows.append((spec_by_id[e['entity_id']]['priority'], e['entity_id'], s))
            semantic_by_id[e['entity_id']] = s
    order = [(eid, s) for _, eid, s in sorted(rows)]
    anchor_of = {}
    for e in entities:
        eid = e['entity_id']
        sem = semantic_by_id.get(eid)
        if not sem:
            continue
        spec = spec_by_id[eid]
        if spec['mount'] == 'inset':
            continue       # sorted by priority: after the floor pieces, so their failures are not multiplied by inset positions
        if spec['mount'] == 'surface':
            declared = e.get('supported_by_entity_id') or e.get('support_entity_id') or (e.get('selected_support_surface') or {}).get('parent_entity_id')
            wanted = [spec['parent']]
            anchor_of[eid] = declared if declared in semantic_by_id else next((x for x, xs in order if xs in wanted), None)
            continue
        wanted = spec.get('beside') or spec.get('in_front_of') or spec.get('around')
        if wanted:
            wanted = [wanted] if isinstance(wanted, str) else list(wanted)
            anchor_of[eid] = next((x for x, xs in order if xs in wanted), None)
    dependents = [(eid, s) for eid, s in order if anchor_of.get(eid)]
    result = [(eid, s) for eid, s in order if not anchor_of.get(eid)]
    for child in dependents:
        parent = anchor_of[child[0]]
        index = next((i for i, (eid, _) in enumerate(result) if eid == parent), None)
        if index is None:
            result.append(child)
            continue
        while index + 1 < len(result) and anchor_of.get(result[index + 1][0]) == parent:
            index += 1
        result.insert(index + 1, child)
    return result


# --------------------------------------------------------------------------------------------------- stage 2: assets replace envelopes
FRONT_VECTORS = {'+X': (1, 0), '-X': (-1, 0), '+Y': (0, 1), '-Y': (0, -1)}


def accepts(semantic, candidate):
    return candidate_semantic(candidate) in ACCEPTS.get(semantic, {semantic})


def candidate_semantic(candidate):
    key = candidate.get('normalized_category') or candidate.get('binding_semantic_key') or candidate.get('category')
    return SEMANTIC_ALIASES.get(key, key)


def fit(envelope, candidate, min_fill=None, tolerance=0.01):
    """Placement of `candidate` inside `envelope`, or None. Same semantics and every side no longer than the envelope's."""
    if candidate_semantic(candidate) not in ACCEPTS.get(envelope.semantic, {envelope.semantic}):
        return None
    dims = candidate['dimensions_m']
    axis = FRONT_VECTORS.get(candidate.get('canonical_front_axis', '+Y'), (0, 1))
    wa, da = (dims[0], dims[1]) if axis[1] else (dims[1], dims[0])   # lateral and depth of the asset in its own frame
    ha = dims[2]
    if wa > envelope.w + tolerance or da > envelope.d + tolerance or ha > envelope.h + tolerance:
        return None
    floor = min_fill if min_fill is not None else SPECS[envelope.semantic].get('min_fill', 0.45)
    if envelope.mount != 'cover' and (wa * da) / (envelope.w * envelope.d) < floor:
        return None
    fx, fy = envelope.front
    back = (envelope.center[0] - fx * envelope.d / 2, envelope.center[1] - fy * envelope.d / 2)
    centre = (back[0] + fx * da / 2, back[1] + fy * da / 2)      # back plane stays where the envelope's back is
    if envelope.mount == 'ceiling':
        z0 = envelope.z0 + envelope.h - ha
    elif envelope.mount == 'wall':
        z0 = envelope.z0 + (envelope.h - ha) / 2
    else:
        z0 = envelope.z0
    yaw = (math.degrees(math.atan2(fy, fx)) - math.degrees(math.atan2(axis[1], axis[0]))) % 360
    sx, sy = (da, wa) if fx else (wa, da)
    bbox = [[round(centre[0] - sx / 2, 5), round(centre[1] - sy / 2, 5), round(z0, 5)],
            [round(centre[0] + sx / 2, 5), round(centre[1] + sy / 2, 5), round(z0 + ha, 5)]]
    return dict(center_xy_m=[round(centre[0], 5), round(centre[1], 5)], yaw_deg=round(yaw, 3), base_z_m=round(z0, 5), size_m=[wa, da, ha],
                bbox_m=bbox, fill=round((wa * da) / (envelope.w * envelope.d), 3), world_front_vector_xy=[fx, fy])


def assign_assets(envelopes, candidates_by_entity, min_fill=None):
    """Largest-fill first-fit per envelope. Returns ({entity_id: (candidate, placement)}, [entity ids with no fitting asset])."""
    chosen, missing = {}, []
    for eid, env in envelopes.items():
        best = None
        for candidate in candidates_by_entity.get(eid, []):
            placement = fit(env, candidate, min_fill)
            if placement and (best is None or placement['fill'] > best[1]['fill']):
                best = (candidate, placement)
        if best:
            chosen[eid] = best
        elif env.mount != 'cover':
            missing.append(eid)
    tighten(envelopes, chosen)
    return chosen, missing


def _shift(placement, dx, dy):
    placement['center_xy_m'] = [round(placement['center_xy_m'][0] + dx, 5), round(placement['center_xy_m'][1] + dy, 5)]
    (a, b, c), (d, e, f) = placement['bbox_m']
    placement['bbox_m'] = [[round(a + dx, 5), round(b + dy, 5), c], [round(d + dx, 5), round(e + dy, 5), f]]


def tighten(envelopes, chosen, chair_gap=0.04):
    """Asset boxes are smaller than their envelopes. Close the slack where the relation needs it, always inside the envelope:
    a piece placed beside another (counter run, bedside table) leans toward it, and a chair slides to `chair_gap` from its table."""
    for eid, env in envelopes.items():
        if eid not in chosen:
            continue
        candidate, placement = chosen[eid]
        if env.neighbor and env.neighbor[0] in chosen and env.neighbor[0] in envelopes:
            anchor_env = envelopes[env.neighbor[0]]
            anchor_candidate, anchor_placement = chosen[env.neighbor[0]]
            side = env.neighbor[1]
            lx, ly = anchor_env.lateral
            mine = (env.w - placement['size_m'][0]) / 2
            theirs = (anchor_env.w - anchor_placement['size_m'][0]) / 2
            if not anchor_placement.get('leaned'):
                _shift(anchor_placement, side * lx * theirs, side * ly * theirs)
                anchor_placement['leaned'] = True
            _shift(placement, -side * lx * mine, -side * ly * mine)
            placement['leaned'] = True
    for eid, env in envelopes.items():
        if env.attached_to and eid in chosen and env.attached_to in chosen:
            table = chosen[env.attached_to][1]['bbox_m']
            placement = chosen[eid][1]
            fx, fy = env.front
            (x0, y0, _), (x1, y1, _) = placement['bbox_m']
            (tx0, ty0, _), (tx1, ty1, _) = table
            # distance along the chair's front from the chair's front edge to the table's near edge
            if fx > 0:
                gap = tx0 - x1
            elif fx < 0:
                gap = x0 - tx1
            elif fy > 0:
                gap = ty0 - y1
            else:
                gap = y0 - ty1
            if gap > chair_gap + 1e-6:
                _shift(placement, fx * (gap - chair_gap), fy * (gap - chair_gap))


# --------------------------------------------------------------------------------------------------- whole home
def attempts(room, rules):
    """(door-to-door radius, access path width) per attempt, most demanding first. Profile current: carry radius, then body radius,
    no access check. With access_reachability (GEN-07/GEN-08): carry radius with the audit's main width, then body radius with its
    minimum width (two attempts, so a room costs at most twice the node budget, as before)."""
    radii = (rules.c('CARRY_RADIUS_M'), rules.c('ROBOT_RADIUS_M'))
    cls = room_class(room, rules)
    if not rules.feature('access_reachability') or cls is None or cls in rules.access['skip_room_classes']:
        return [(r, None) for r in radii]
    acc = rules.access
    w_min = acc['path_min_by_class'].get(cls, acc['path_min_m'])
    w_main = max(w_min, acc['path_main_by_class'].get(cls, acc['path_main_m']))
    return [(radii[0], w_main), (radii[1], w_min)]     # preferred (soft), then the audit's fail threshold (hard)


def layout_room(room, plan, entities, node_budget=40000, relations=None, pool_sizes=None, rules=None,
                native_size_overrides=None):
    rules = rules or RULES
    order = plan_order(entities, rules)
    start = time.monotonic()
    # Leave room for a 0.55 m wide load between the doors when the room allows it; otherwise settle for a body (0.35 m).
    for radius, width in attempts(room, rules):
        solver = Solver(room, plan, entities, node_budget, relations=relations, pool_sizes=pool_sizes, radius=radius, rules=rules,
                        access_width=width, native_size_overrides=native_size_overrides)
        ok = solver.solve(order)
        if ok:
            break
    solver.passage_radius_m = solver.radius
    if ok:
        solver.failure = None
    envelopes = {e.entity_id: e for k, e in solver.placed.items() if k == e.entity_id}
    for eid, env in envelopes.items():
        spec = solver.spec(eid, env.semantic)
        if spec.get('beside'):
            anchor = next((a for a in envelopes.values() if a.semantic == spec['beside'] and a is not env), None)
            if anchor is not None:
                side = (env.center[0] - anchor.center[0]) * anchor.lateral[0] + (env.center[1] - anchor.center[1]) * anchor.lateral[1]
                env.neighbor = (anchor.entity_id, 1 if side > 0 else -1)
        if spec.get('around'):
            keys = [spec['around']] if isinstance(spec['around'], str) else spec['around']
            near = [a for a in envelopes.values() if a.semantic in keys]
            if near:
                env.attached_to = min(near, key=lambda a: math.hypot(a.center[0] - env.center[0], a.center[1] - env.center[1])).entity_id
    return dict(room_id=room['room_id'], inner=solver.inner, passed=ok, passage_radius_m=solver.radius, failure=solver.failure, nodes=solver.nodes, elapsed_s=round(time.monotonic() - start, 3),
                height=solver.height, envelopes=envelopes, unplaced=[eid for eid, sem in order if eid not in envelopes and solver.spec(eid, sem)['mount'] != 'cover'],
                optional_unplaced=[eid for eid, sem in order if eid not in envelopes and solver.spec(eid, sem)['mount'] == 'cover'],
                rules_profile=rules.profile, access_width_m=solver.access_width)


def _asset_box(candidate):
    dims = candidate['dimensions_m']
    axis = FRONT_VECTORS.get(candidate.get('canonical_front_axis', '+Y'), (0, 1))
    return (dims[0], dims[1], dims[2]) if axis[1] else (dims[1], dims[0], dims[2])


def layout_home(manifest, candidates_by_entity=None, node_budget=40000, min_fill=None, profile=None):
    rules = layout_rules.load(profile or 'current')
    plan = manifest['floor_plan']
    result = dict(rooms={}, assignments={}, missing=[])
    for room in plan['rooms']:
        entities = [e for e in manifest['entities'] if e['room_id'] == room['room_id']]
        pools = {}
        for e in entities:
            sem = semantic_of(e)
            pools[sem] = [c['dimensions_m'] and _asset_box(c) for c in (candidates_by_entity or {}).get(e['entity_id'], [])]
        relations = {r['subject']: (r['object'], r['minimum_m'], r['maximum_m']) for r in manifest.get('joint_request', {}).get('relations', [])
                     if r.get('kind') == 'distance'}
        report = layout_room(room, plan, entities, node_budget, relations, {k: v for k, v in pools.items() if v}, rules=rules)
        result['rooms'][room['room_id']] = report
        if candidates_by_entity is not None:
            chosen, missing = assign_assets(report['envelopes'], candidates_by_entity, min_fill)
            result['assignments'].update(chosen)
            result['missing'] += missing
    return result


def _wall_side(env, grid_inner, tol=0.03):
    fx, fy = env.front
    x0, y0, x1, y1 = env.rect()
    ix0, iy0, ix1, iy1 = grid_inner
    if fy > 0 and abs(y0 - iy0) < tol:
        return 'S'
    if fy < 0 and abs(y1 - iy1) < tol:
        return 'N'
    if fx > 0 and abs(x0 - ix0) < tol:
        return 'W'
    if fx < 0 and abs(x1 - ix1) < tol:
        return 'E'
    return None


def apply_to_manifest(manifest, result):
    """Copy of the manifest whose entities carry the replaced assets' poses (for the audits). Envelopes without an asset keep the envelope box."""
    out = json.loads(json.dumps(manifest))
    for e in out['entities']:
        env, inner = None, None
        for room in result['rooms'].values():
            if e['entity_id'] in room['envelopes']:
                env, inner = room['envelopes'][e['entity_id']], room['inner']
        got = result['assignments'].get(e['entity_id'])
        if env is None:
            continue
        if got:
            candidate, p = got
            e.update(center_xy_m=p['center_xy_m'], yaw_deg=p['yaw_deg'], base_z_m=p['base_z_m'], dimensions_m=list(candidate['dimensions_m']),
                     world_front_vector_xy=p['world_front_vector_xy'], world_bbox_m=p['bbox_m'])
            for key in ('asset_id', 'canonical_front_axis'):
                if key in candidate:
                    e[key] = candidate[key]
        else:
            x0, y0, x1, y1 = env.rect()
            e.update(center_xy_m=list(env.center), base_z_m=env.z0, dimensions_m=[env.w, env.d, env.h], yaw_deg=0.0,
                     world_front_vector_xy=list(env.front), world_bbox_m=[[x0, y0, env.z0], [x1, y1, env.z0 + env.h]], envelope_only=True)
            e['dimensions_m'] = [x1 - x0, y1 - y0, env.h]
            e['world_front_vector_xy'] = list(env.front)
        e['wall_anchor'] = _wall_side(env, inner)
        for key in ('actual_center_xy_m', 'wall_fit_correction_xy_m', 'visual_footprint_polygon_xy_m', 'floor_body_geometry_evidence'):
            e.pop(key, None)
    return out


def validate(result, eps=1e-6):
    """3-D checks on the final asset (or envelope) boxes: nothing outside the room, no volume shared, nothing in a door or window zone.
    Stacked pieces (television on its console) and floor covers are excluded from the overlap test."""
    problems = []
    for rid, room in result['rooms'].items():
        boxes = {}
        for eid, env in room['envelopes'].items():
            got = result['assignments'].get(eid)
            if got:
                (x0, y0, z0), (x1, y1, z1) = got[1]['bbox_m']
                boxes[eid] = (x0, y0, z0, x1, y1, z1)
            else:
                boxes[eid] = env.box()
        ix0, iy0, ix1, iy1 = room['inner']
        for eid, b in boxes.items():
            env = room['envelopes'][eid]
            if b[0] < ix0 - 0.011 or b[1] < iy0 - 0.011 or b[3] > ix1 + 0.011 or b[4] > iy1 + 0.011 or b[5] > room['height'] + eps:
                problems.append((rid, eid, 'outside_room'))
        ids = [eid for eid in boxes if room['envelopes'][eid].mount != 'cover']
        for a, b in itertools.combinations(ids, 2):
            ea, eb = room['envelopes'][a], room['envelopes'][b]
            if ea.parent == b or eb.parent == a:
                continue
            A, B = boxes[a], boxes[b]
            if all(min(A[i + 3], B[i + 3]) - max(A[i], B[i]) > 1e-4 for i in range(3)):
                problems.append((rid, a + ' x ' + b, 'volume_overlap'))
    return problems


# --------------------------------------------------------------------------------------------------- bridge to the chain
def contract_yaw_deg(front):
    """Yaw the chain stores for an entity whose world front vector is `front` (its +Y reference turned by this angle)."""
    angle = (math.degrees(math.atan2(front[1], front[0])) - 90.0) % 360.0
    return angle - 360.0 if angle >= 180.0 - 1e-9 else angle


def apply_to_entities(entities, plan, relations=None, candidates_by_entity=None, frozen=(), node_budget=40000, profile=None):
    """Replace the proxy poses of `entities` (in place) by the envelope layout, room by room.

    Only center, contract yaw and wall anchor change: the chain's own joint search still runs on real assets and treats these as ordering
    preferences. A room is left untouched when any of its entities is frozen, or when the envelopes do not all fit. `profile` selects the
    rule table profile (layout_rules.yaml; default current). An inset (sink or cooktop in a counter) only gets its centre and yaw: the
    support search places it on the counter, so it gets no size contract (_envelope_m). When a selected native asset is larger than its
    first envelope, the room is retried with that asset's measured box as the envelope. If that retry cannot place the room, a candidate
    that fits the original envelope is allowed to keep the procedural pose; only an entity with no fitting candidate is left untouched and
    reported. The joint search and saved-geometry acceptance remain authoritative. Returns a report."""
    rules = layout_rules.load(profile or 'current')
    frozen = set(frozen or ())
    rel = {r['subject']: (r['object'], r.get('minimum_m', r.get('min')), r.get('maximum_m', r.get('max')))
           for r in (relations or []) if r.get('kind') == 'distance' and r.get('subject')}
    rel = {k: v for k, v in rel.items() if v[1] is not None and v[2] is not None}
    plan = dict(plan, wall_height_m=float(plan.get('wall_height_m', 2.8)))
    report = dict(schema='rhg.envelope_layout.v1', rooms={}, applied=[], untouched=[])
    if rules.profile != 'current':
        report['layout_rules'] = rules.summary()
    for room in plan['rooms']:
        rid = room['room_id']
        members = [e for e in entities if e.get('room_id') == rid]
        if not members:
            continue
        if frozen & {e['entity_id'] for e in members}:
            report['rooms'][rid] = dict(status='skipped_frozen_entities')
            continue
        pools = {}
        for e in members:
            sem = semantic_of(e)
            boxes = [_asset_box(c) for c in (candidates_by_entity or {}).get(e['entity_id'], []) if c.get('dimensions_m')]
            if boxes:
                pools.setdefault(sem, []).extend(boxes)
        result = layout_room(room, plan, members, node_budget, rel, pools, rules=rules)
        native_retry = {}
        fitting_by_entity = {}
        if not result['unplaced'] and candidates_by_entity is not None:
            for eid, env in result['envelopes'].items():
                if env.mount == 'inset':
                    continue
                candidates = candidates_by_entity.get(eid, [])
                fitting = [c for c in candidates if fits_envelope(c, (env.w, env.d, env.h))]
                fitting_by_entity[eid] = fitting
                oversized = [c for c in candidates if c.get('dimensions_m') and not fits_envelope(c, (env.w, env.d, env.h))]
                if oversized:
                    native_retry[eid] = [_asset_box(c) for c in oversized]
        if native_retry and os.environ.get('RHG_ENVELOPE_NATIVE_RETRY', '1') == '0':   # A/B switch: pre-029 skip behaviour
            native_retry = {}
        if native_retry:
            retried = layout_room(room, plan, members, node_budget, rel, pools, rules=rules,
                                  native_size_overrides=native_retry)
            if not retried['unplaced']:
                result = retried
                report.setdefault('native_size_retries', []).append(dict(room_id=rid, entities=sorted(native_retry), status='placed',
                                                                          nodes=retried['nodes'], elapsed_s=retried['elapsed_s']))
            else:
                report.setdefault('native_size_retries', []).append(dict(room_id=rid, entities=sorted(native_retry), status='infeasible',
                                                                          nodes=retried['nodes'], elapsed_s=retried['elapsed_s'], failure=retried['failure']))
        status = 'placed' if not result['unplaced'] else 'incomplete'
        report['rooms'][rid] = dict(status=status, nodes=result['nodes'], elapsed_s=result['elapsed_s'], failure=result['failure'],
                                    unplaced=result['unplaced'])
        if rules.profile != 'current':
            report['rooms'][rid].update(passage_radius_m=result['passage_radius_m'], access_width_m=result['access_width_m'])
        if result['unplaced']:
            report['untouched'] += [e['entity_id'] for e in members]
            continue
        by_id = {e['entity_id']: e for e in members}
        for eid, env in result['envelopes'].items():
            entity = by_id.get(eid)
            if entity is None:
                continue
            if env.mount != 'inset' and candidates_by_entity is not None:
                selected = candidates_by_entity.get(eid, [])
                fitting = [c for c in selected if fits_envelope(c, (env.w, env.d, env.h))]
                incompatible = [c for c in selected if not fits_envelope(c, (env.w, env.d, env.h))]
                if not selected or not fitting:
                    report.setdefault('envelope_size_skipped', []).append(dict(
                        entity_id=eid, envelope_m=[env.w, env.d, env.h],
                        reason='selected_native_size_exceeds_envelope' if incompatible else 'candidate_size_unknown',
                        incompatible_candidates=[dict(asset_id=c.get('asset_id'), native_box_m=list(_asset_box(c)))
                                                 for c in incompatible],
                        action='retain_original_entity_preferences_after_native_size_retry'))
                    report['untouched'].append(eid)
                    continue
            entity['center_xy_m'] = [round(env.center[0], 5), round(env.center[1], 5)]
            entity['contract_yaw_deg'] = contract_yaw_deg(env.front)
            if env.mount == 'inset':
                report.setdefault('inset_preference_only', []).append(eid)
                report['applied'].append(eid)
                continue
            side = _wall_side(env, result['inner'])
            if side:
                entity['wall_anchor'] = side
            entity['_envelope_m'] = [env.w, env.d, env.h]
            report['applied'].append(eid)
        report['untouched'] += [e['entity_id'] for e in members if e['entity_id'] not in result['envelopes']]
    return report


def fits_envelope(candidate, size, tolerance=0.03):
    """True when the candidate's box (in the envelope frame) is no larger than the envelope `size` = (w, d, h)."""
    box = _asset_box(candidate)
    return all(box[i] <= size[i] + tolerance for i in range(3))
