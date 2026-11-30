#!/usr/bin/env python3
"""Render a floorplan library entry as a labelled JPG and a metric truth sidecar.

Example using the original, hand-authored synthetic drawing (from repo root):
  python3 tools/floorplan/render_sample_floorplan.py \
    --input examples/floorplan/synthetic_apartment.json \
    --plan-index 0 --output examples/floorplan/synthetic_apartment.jpg \
    --pixels-per-meter 73

Pillow is the only non-stdlib dependency. Coordinates in bounds_m are Cartesian;
bounds_px and dimension line_px use the saved image's top-left origin.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


_LABELS = {
    'living_room': ('客厅', 'Living room'),
    'master_bedroom': ('主卧', 'Master bedroom'),
    'guest_bedroom': ('次卧', 'Bedroom'),
    'bedroom': ('次卧', 'Bedroom'),
    'kitchen': ('厨房', 'Kitchen'),
    'bathroom': ('卫生间', 'Bathroom'),
    'dining_room': ('餐厅', 'Dining room'),
    'balcony': ('阳台', 'Balcony'),
    'hallway': ('走廊', 'Hallway'),
    'corridor': ('走廊', 'Hallway'),
    'study': ('书房', 'Study'),
}


def _find_chinese_font() -> Path | None:
    # Restrict Noto matches to CJK fonts: other Noto scripts lack Chinese glyphs.
    roots = [Path('/usr/share/fonts'), Path('/usr/local/share/fonts'),
             Path('/System/Library/Fonts'), Path('/Library/Fonts'),
             Path.home() / 'Library/Fonts', Path.home() / '.local/share/fonts',
             Path.home() / '.fonts', Path('C:/Windows/Fonts')]
    patterns = ('NotoSansCJK*', 'NotoSerifCJK*', '*SourceHanSans*', '*SourceHanSerif*',
                '*wqy*', '*WenQuanYi*', 'PingFang*', 'STHeiti*', 'msyh*', 'simhei*')
    for pattern in patterns:
        for root in roots:
            for path in sorted(root.rglob(pattern)) if root.is_dir() else []:
                if path.suffix.casefold() in {'.ttf', '.ttc', '.otf'}:
                    try:
                        ImageFont.truetype(str(path), 18)
                    except OSError:
                        continue
                    return path
    return None


def _latin_font(size: int):
    for name in ('DejaVuSans.ttf', '/System/Library/Fonts/Supplemental/Arial.ttf',
                 '/Library/Fonts/Arial.ttf'):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_sample_floorplan(
    corpus_path: str | Path, output: str | Path, *, plan_index: int | None = None,
    plan_id: str | None = None, pixels_per_meter: float = 64.0,
) -> dict:
    """Write output JPG and <stem>.truth.json; return the truth dictionary.

    The same inputs and fonts produce identical bytes. Pixel bounds retain
    subpixel coordinates; raster strokes are rounded only by Pillow.
    """
    if (not isinstance(pixels_per_meter, (int, float)) or isinstance(pixels_per_meter, bool)
            or not math.isfinite(pixels_per_meter) or pixels_per_meter <= 0):
        raise ValueError('pixels_per_meter must be a positive finite number')
    if plan_id is not None and plan_index is not None:
        raise ValueError('Use either plan_index or plan_id')
    corpus_path, output = Path(corpus_path), Path(output)
    if output.suffix.casefold() not in {'.jpg', '.jpeg'}:
        raise ValueError('Sample output must be JPG or JPEG')
    corpus_bytes = corpus_path.read_bytes()
    plans = json.loads(corpus_bytes)['plans']
    if plan_id is not None:
        matches = [i for i, plan in enumerate(plans) if plan.get('plan_id') == plan_id]
        if len(matches) != 1:
            raise ValueError(f'Expected one plan with ID {plan_id!r}; found {len(matches)}')
        plan_index = matches[0]
    if plan_index is None:
        plan_index = 0
    if not isinstance(plan_index, int) or isinstance(plan_index, bool) or not 0 <= plan_index < len(plans):
        raise ValueError('plan_index is outside the plans list')
    plan = plans[plan_index]
    rooms = plan['rooms']
    if not rooms:
        raise ValueError('Selected plan has no rooms')
    for room in rooms:
        bounds = room['bounds_m']
        if (len(bounds) != 4 or any(not math.isfinite(v) for v in bounds)
                or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]):
            raise ValueError(f'Invalid room bounds: {room.get("room_id")}')
    min_x = min(r['bounds_m'][0] for r in rooms)
    min_y = min(r['bounds_m'][1] for r in rooms)
    max_x = max(r['bounds_m'][2] for r in rooms)
    max_y = max(r['bounds_m'][3] for r in rooms)
    margin = 100
    width = math.ceil((max_x - min_x) * pixels_per_meter) + 2 * margin
    height = math.ceil((max_y - min_y) * pixels_per_meter) + 2 * margin
    image = Image.new('RGB', (width, height), 'white')
    draw = ImageDraw.Draw(image)
    chinese_font = _find_chinese_font()
    name_font = ImageFont.truetype(str(chinese_font), 19) if chinese_font else _latin_font(17)
    area_font, dimension_font = _latin_font(16), _latin_font(14)
    wall_color, symbol_color = '#20242a', '#354a5c'
    wall_width = max(5, round(pixels_per_meter * .11))

    def point(x, y):
        return [margin + (x - min_x) * pixels_per_meter,
                margin + (max_y - y) * pixels_per_meter]

    truth_rooms = []
    for room in rooms:
        x0, y0, x1, y1 = room['bounds_m']
        left, top = point(x0, y1)
        right, bottom = point(x1, y0)
        draw.line([(left, top), (right, top), (right, bottom), (left, bottom), (left, top)],
                  fill=wall_color, width=wall_width, joint='curve')
        chinese, english = _LABELS.get(room['room_type'], ('房间', room['room_type']))
        label = chinese if chinese_font else english
        area = (x1 - x0) * (y1 - y0)
        area_text = f'{area:.1f} m²'
        truth_rooms.append({
            'room_id': room['room_id'], 'room_type': room['room_type'],
            'bounds_m': list(room['bounds_m']), 'bounds_px': [left, top, right, bottom],
            'label': label, 'area_m2': area, 'area_text': area_text,
        })

    # The library encodes openings by orientation, wall line and metric interval.
    # Door arcs show a quarter swing; windows use three parallel glazing lines.
    opening_counts = {'doors': 0, 'windows': 0}
    for kind in opening_counts:
        for opening in plan.get(kind, []):
            orientation = opening['wall_orientation']
            if orientation not in {'H', 'V'}:
                raise ValueError(f'Unsupported opening orientation: {orientation}')
            line = opening['wall_line_m']
            lo, hi = opening['door_interval_m' if kind == 'doors' else 'window_interval_m']
            a, b = (point(lo, line), point(hi, line)) if orientation == 'H' else (
                point(line, hi), point(line, lo))
            draw.line((tuple(a), tuple(b)), fill='white', width=wall_width * 3)
            if kind == 'windows':
                for offset in (-3, 0, 3):
                    shift = [0, offset] if orientation == 'H' else [offset, 0]
                    draw.line((a[0] + shift[0], a[1] + shift[1],
                               b[0] + shift[0], b[1] + shift[1]), fill=symbol_color, width=1)
            else:
                radius = (hi - lo) * pixels_per_meter
                x, y = a
                if orientation == 'H':
                    draw.line((x, y, x, y - radius), fill=symbol_color, width=2)
                    draw.arc((x - radius, y - radius, x + radius, y + radius),
                             270, 360, fill=symbol_color, width=1)
                else:
                    draw.line((x, y, x + radius, y), fill=symbol_color, width=2)
                    draw.arc((x - radius, y - radius, x + radius, y + radius),
                             0, 90, fill=symbol_color, width=1)
            opening_counts[kind] += 1

    for room in truth_rooms:
        left, top, right, bottom = room['bounds_px']
        cx, cy = (left + right) / 2, (top + bottom) / 2
        # Fit long English fallback labels to small rooms without crossing walls.
        font = name_font
        while draw.textbbox((0, 0), room['label'], font=font)[2] > right - left - 14 and getattr(font, 'size', 10) > 10:
            size = font.size - 1
            font = ImageFont.truetype(str(chinese_font), size) if chinese_font else _latin_font(size)
        draw.text((cx, cy - 13), room['label'], font=font, fill=wall_color, anchor='mm')
        draw.text((cx, cy + 13), room['area_text'], font=area_font, fill=wall_color, anchor='mm')

    # Full extent dimensions on all four sides keep labels unambiguous even for
    # narrow RPLAN wall gaps. Every printed dimension explicitly includes mm.
    left, top = point(min_x, max_y)
    right, bottom = point(max_x, min_y)
    dimension_labels = []

    def dimension(a, b, meters, references):
        text = f'{meters * 1000:.0f} mm'
        draw.line((tuple(a), tuple(b)), fill=symbol_color, width=1)
        for p, ref in zip((a, b), references):
            draw.line((tuple(p), tuple(ref)), fill='#999999', width=1)
            draw.line((p[0] - 4, p[1] + 4, p[0] + 4, p[1] - 4), fill=symbol_color, width=2)
        cx, cy = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        box = draw.textbbox((cx, cy), text, font=dimension_font, anchor='mm')
        draw.rectangle((box[0] - 4, box[1] - 3, box[2] + 4, box[3] + 3), fill='white')
        draw.text((cx, cy), text, font=dimension_font, fill=wall_color, anchor='mm')
        dimension_labels.append({'text': text, 'line_px': [a, b], 'length_m': meters})

    for y, wall_y in ((top - 45, top), (bottom + 45, bottom)):
        dimension([left, y], [right, y], max_x - min_x, [[left, wall_y], [right, wall_y]])
    for x, wall_x in ((left - 55, left), (right + 55, right)):
        dimension([x, top], [x, bottom], max_y - min_y, [[wall_x, top], [wall_x, bottom]])

    truth = {
        'schema': 'robohousegen.sample_floorplan_truth.v1',
        'source_corpus': corpus_path.name,
        'source_corpus_sha256': hashlib.sha256(corpus_bytes).hexdigest(),
        'plan_index': plan_index, 'plan_id': plan['plan_id'],
        'image_size_px': [width, height], 'scale_m_per_pixel': 1.0 / pixels_per_meter,
        'pixels_per_meter': pixels_per_meter,
        'coordinate_mapping': {'origin_px': [margin, margin], 'min_x_m': min_x, 'max_y_m': max_y,
                               'image_y_axis': 'down', 'metric_y_axis': 'up'},
        'chinese_font': chinese_font.name if chinese_font else None,
        'english_label_fallback': chinese_font is None,
        'rooms': truth_rooms, 'dimension_labels': dimension_labels,
        'opening_symbol_counts': opening_counts,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, format='JPEG', quality=88, optimize=True, subsampling=0)
    output.with_suffix('.truth.json').write_text(
        json.dumps(truth, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
    return truth


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--input', type=Path, required=True, help='RPLAN library JSON')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--plan-index', type=int, help='Zero-based index (default: 0)')
    selection.add_argument('--plan-id', help='Exact plan_id')
    parser.add_argument('--output', type=Path, required=True, help='JPG output path')
    parser.add_argument('--pixels-per-meter', type=float, default=64.0)
    args = parser.parse_args()
    truth = render_sample_floorplan(args.input, args.output, plan_index=args.plan_index,
                                    plan_id=args.plan_id, pixels_per_meter=args.pixels_per_meter)
    print(json.dumps({'image': str(args.output), 'truth': str(args.output.with_suffix('.truth.json')),
                      'plan_id': truth['plan_id'], 'scale_m_per_pixel': truth['scale_m_per_pixel'],
                      'english_label_fallback': truth['english_label_fallback']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
