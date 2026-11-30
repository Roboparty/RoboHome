"""Top-down layout plan of every room: one PNG per room, drawn from the saved manifest (no Blender).

Walls, doors (opening + swing zone), windows, furniture footprints coloured by role with id/role labels and a front arrow, the front
clearance strip of the pieces that need one, the area a 0.6 m wide walker can reach from the doors, and the audit findings.
Used for the visual review of a room (by a person or a vision model): the labels let a reviewer refer to entities by id.
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

import layout_conventions_audit as base
import room_audit_rules as rules

PX_PER_M = 110
MARGIN_M = 0.7
COLOURS = dict(bed=(168, 196, 232), wardrobe=(200, 170, 130), sofa=(238, 190, 150), coffee_table=(250, 225, 150), television=(140, 140, 150),
               cabinet=(200, 170, 130), dining_table=(190, 220, 170), dining_chair=(150, 190, 150), desk=(190, 200, 140),
               toilet=(190, 230, 235), sink=(190, 230, 235), shower=(150, 215, 230), refrigerator=(225, 225, 235), oven=(235, 150, 140),
               side_table=(235, 205, 215), lamp=(250, 240, 120), plant=(120, 190, 120), rug=(235, 225, 235), armchair=(230, 170, 190))
DEFAULT_COLOUR = (210, 210, 210)
CLEARANCE_M = dict(wardrobe=0.5, kitchen_counter=0.75, toilet=0.45, bathroom_sink=0.5, shower=0.4, stove=0.6)


def _font(size):
    for name in ('DejaVuSans.ttf', 'DejaVuSans', 'Arial.ttf'):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _polys(geometry):
    if geometry.is_empty:
        return []
    return list(getattr(geometry, 'geoms', [geometry]))


def render_room_plans(manifest, out_dir, shell=None, findings=None, config=None):
    """Write <out_dir>/<room_id>.png for every room; returns {room_id: path}."""
    scene = base.Scene(manifest, shell, dict(rules.ROOM_DEFAULTS, **(config or {})))
    rules.rule_circulation(scene)  # same explicit coverage as the local audit, even when findings are omitted
    findings = findings if findings is not None else []
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    small, normal = _font(11), _font(14)
    paths = {}
    for rid, room in scene.rooms.items():
        x0, y0, x1, y1 = room['bounds_m']
        width, height = int((x1 - x0 + 2 * MARGIN_M) * PX_PER_M), int((y1 - y0 + 2 * MARGIN_M) * PX_PER_M)
        legend_rows = [f for f in findings if f.get('room_id') == rid or (f.get('measured') or {}).get('room_id') == rid]
        extra = 22 * (min(len(legend_rows), 9) + 3)
        image = Image.new('RGBA', (width, height + extra), (255, 255, 255, 255))

        def px(x, y):
            return ((x - x0 + MARGIN_M) * PX_PER_M, (y1 - y + MARGIN_M) * PX_PER_M)

        def draw_poly(layer, poly, fill=None, outline=None, w=1):
            for p in _polys(poly):
                points = [px(x, y) for x, y in p.exterior.coords]
                layer.polygon(points, fill=fill, outline=outline, width=w) if fill is not None else layer.line(points, fill=outline, width=w)

        base_layer = ImageDraw.Draw(image, 'RGBA')
        inner = scene.inner(rid)
        outer = box(x0, y0, x1, y1)
        draw_poly(base_layer, outer, fill=(120, 120, 120, 255))
        draw_poly(base_layer, inner, fill=(250, 250, 247, 255))
        # walkable area for a 0.6 m walker from the doors (shown only where it exists)
        blocking = [scene.poly[e['entity_id']] for e in rules.floor_items(scene, rid) if e.get('role') not in rules.CHAIRS]
        free = inner.difference(unary_union(blocking)) if blocking else inner
        doors = rules.door_points(scene, rid)
        cls = rules.room_class(scene, rid)
        w_min = scene.cfg['path_min_by_class'].get(cls, scene.cfg['path_min_m'])
        overlay = Image.new('RGBA', image.size, (0, 0, 0, 0))
        layer = ImageDraw.Draw(overlay, 'RGBA')
        for part in rules._components(free.buffer(-w_min / 2)):
            if any(part.distance(d) <= scene.cfg['door_reach_m'] for d in doors):
                draw_poly(layer, part.buffer(w_min / 2).intersection(inner), fill=(120, 200, 120, 70))
        for z in scene.keepouts:
            if z['box'].intersects(inner):
                draw_poly(layer, z['box'].intersection(inner), fill=(230, 90, 90, 60), outline=(200, 60, 60, 200))
        # clearance strips
        for e in scene.entities:
            if e['room_id'] != rid or e.get('base_z_m', 0) > 0.05:
                continue
            kind = base._kind(scene, e)
            depth = CLEARANCE_M.get(kind)
            front = base.front_of(e)
            if depth and front:
                poly = scene.poly[e['entity_id']]
                fx, fy = front
                reach = max((x - poly.centroid.x) * fx + (y - poly.centroid.y) * fy for x, y in poly.exterior.coords)
                nx, ny = -fy, fx
                half = max(abs((x - poly.centroid.x) * nx + (y - poly.centroid.y) * ny) for x, y in poly.exterior.coords)
                cx, cy = poly.centroid.x + fx * reach, poly.centroid.y + fy * reach
                strip = Polygon([(cx + nx * half, cy + ny * half), (cx - nx * half, cy - ny * half),
                                 (cx - nx * half + fx * depth, cy - ny * half + fy * depth), (cx + nx * half + fx * depth, cy + ny * half + fy * depth)])
                draw_poly(layer, strip.intersection(inner), fill=(255, 210, 90, 60))
        image = Image.alpha_composite(image, overlay)
        draw = ImageDraw.Draw(image, 'RGBA')
        # openings
        for d in scene.portals:
            if rid in d.get('room_ids', []) and d.get('door_interval_m'):
                lo, hi = d['door_interval_m']
                if d.get('portal_kind') == 'open_connection':
                    line, half = d['wall_line_m'], scene.half_wall
                    opening = (box(line - half, lo, line + half, hi) if d.get('wall_orientation') == 'V'
                               else box(lo, line - half, hi, line + half))
                    draw_poly(draw, opening.intersection(outer), fill=(250, 250, 247, 255))
                a, b = ((d['wall_line_m'], lo), (d['wall_line_m'], hi)) if d.get('wall_orientation') == 'V' else ((lo, d['wall_line_m']), (hi, d['wall_line_m']))
                draw.line([px(*a), px(*b)], fill=(80, 170, 90, 255), width=7)
        for wdw in scene.__dict__.get('windows', []) or manifest['floor_plan'].get('windows', []):
            if wdw.get('room_id') == rid:
                lo, hi = wdw['window_interval_m']
                a, b = ((wdw['wall_line_m'], lo), (wdw['wall_line_m'], hi)) if wdw.get('wall_orientation') == 'V' else ((lo, wdw['wall_line_m']), (hi, wdw['wall_line_m']))
                draw.line([px(*a), px(*b)], fill=(90, 160, 230, 255), width=7)
        # furniture
        flagged = {}
        for f in findings:
            if f.get('entity_id'):
                flagged[f['entity_id']] = 'fail' if (flagged.get(f['entity_id']) == 'fail' or f['severity'] == 'fail') else 'warn'
        order = sorted((e for e in scene.entities if e['room_id'] == rid), key=lambda e: -scene.poly[e['entity_id']].area)
        for e in order:
            poly = scene.poly[e['entity_id']]
            colour = COLOURS.get(e.get('role'), DEFAULT_COLOUR)
            alpha = 150 if e.get('base_z_m', 0) > 0.05 else 235
            ring = {'fail': (210, 40, 40, 255), 'warn': (235, 150, 30, 255)}.get(flagged.get(e['entity_id']), (60, 60, 60, 255))
            draw_poly(draw, poly, fill=colour + (alpha,), outline=ring, w=3 if e['entity_id'] in flagged else 1)
            cx, cy = px(poly.centroid.x, poly.centroid.y)
            draw.text((cx, cy - 6), '%s' % e.get('role'), fill=(20, 20, 20, 255), font=small, anchor='mm')
            draw.text((cx, cy + 7), str(e['entity_id'])[:22], fill=(70, 70, 70, 255), font=_font(9), anchor='mm')
            front = base.front_of(e)
            if front:
                tip = px(poly.centroid.x + front[0] * 0.38, poly.centroid.y + front[1] * 0.38)
                draw.line([(cx, cy), tip], fill=(30, 30, 160, 255), width=2)
                draw.ellipse([tip[0] - 3, tip[1] - 3, tip[0] + 3, tip[1] + 3], fill=(30, 30, 160, 255))
        draw.text((8, 6), '%s (%s)   %.1f x %.1f m inside the walls   1 m = %d px' % (rid, scene.rooms[rid].get('room_type'),
                  x1 - x0 - 2 * scene.half_wall, y1 - y0 - 2 * scene.half_wall, PX_PER_M), fill=(0, 0, 0, 255), font=normal)
        draw.text((8, 24), 'green: %.2f m rectangle proxy route from portals   red: door swing   yellow: front clearance   arrow: front   '
                  'ring red/orange: fail/warn' % w_min, fill=(60, 60, 60, 255), font=_font(10))
        y = height + 6
        draw.text((8, y), 'findings in this room: %d' % len(legend_rows), fill=(0, 0, 0, 255), font=normal)
        y += 20
        coverage = scene.circulation_diagnostics[rid]
        draw.text((8, y), 'local circulation: %s%s; physical use: not verified' %
                  (coverage['status'], ' (%s)' % coverage['reason'] if coverage.get('reason') else ''),
                  fill=(60, 60, 60, 255), font=_font(10))
        for f in legend_rows[:9]:
            y += 20
            colour = (190, 30, 30, 255) if f['severity'] == 'fail' else (200, 120, 20, 255)
            draw.text((8, y), '%s  %s  %s' % (f['severity'].upper(), f['rule'], f['message'][:96]), fill=colour, font=_font(11))
        path = out_dir / ('%s.png' % rid)
        image.convert('RGB').save(path)
        paths[rid] = str(path)
    return paths
