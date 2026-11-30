#!/usr/bin/env python3
"""Regenerate the original synthetic image and its CPU regression evidence.

Run from the repository root with Pillow, NumPy and OpenCV installed:
  python examples/floorplan/generate_synthetic_fixture.py

The observation is deliberately simulated from this hand-authored drawing. It
is not a recorded VLM response. Wall-line evidence uses the real OpenCV path.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

from PIL import Image


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))
from tools.floorplan.render_sample_floorplan import render_sample_floorplan
import floorplan_image


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')


def main():
    examples = ROOT / 'examples/floorplan'
    fixtures = ROOT / 'tests/fixtures/floorplan'
    corpus = examples / 'synthetic_apartment.json'
    image_path = examples / 'synthetic_apartment.jpg'
    truth = render_sample_floorplan(corpus, image_path, pixels_per_meter=73)
    with Image.open(image_path) as image:
        width, height, horizontal, vertical, wall_evidence = floorplan_image._wall_lines(image.convert('RGB'))
    observation = {
        'provenance': {
            'kind': 'synthetic_hand_authored_observation',
            'description': 'Simulated visual observation of the original drawing; not a model response.',
            'source': 'examples/floorplan/synthetic_apartment.json',
        },
        'rooms': [dict(
            label=room['label'],
            room_type='bedroom' if room['room_type'] == 'master_bedroom' else room['room_type'],
            bbox_1000=[round(value * 1000 / extent, 3)
                       for value, extent in zip(room['bounds_px'], (width, height, width, height))],
            confidence=1.0, area_text=room['area_text']) for room in truth['rooms']],
        'doors': [], 'windows': [],
        'dimension_labels': [
            {'text': text, 'line_1000': [box], 'confidence': 1.0}
            for text, box in (
                ('9400 mm', [330, 70, 660, 90]),
                ('6700 mm', [30, 450, 70, 470]),
                ('6700 mm', [930, 450, 970, 470]),
                ('9400 mm', [330, 910, 660, 930]),
            )
        ],
        'notes': ['Original synthetic drawing with simulated room/text observations.'],
    }
    scale = truth['scale_m_per_pixel']
    plan, report = floorplan_image.build_floorplan_plan(
        observation, image_size=(width, height), scale_m_per_pixel=scale,
        horizontal_lines=horizontal, vertical_lines=vertical, wall_evidence=wall_evidence)
    # Store raw pixel-to-meter arithmetic as the deliberate rounding regression.
    # Production correctly emits millimeters; rounded topology must reject these
    # raw boundaries until the rooms are rounded by build_floorplan_plan.
    snaps = [row['opencv_wall_snaps_px'] for row in report['room_evidence']]
    min_x = min(row['left'] for row in snaps)
    max_y = max(row['bottom'] for row in snaps)
    raw_rooms = [dict(room, bounds_m=[
        (snap['left'] - min_x) * scale, (max_y - snap['bottom']) * scale,
        (snap['right'] - min_x) * scale, (max_y - snap['top']) * scale,
    ]) for room, snap in zip(plan['rooms'], snaps)]
    by_id = {room['room_id']: room['bounds_m'] for room in plan['rooms']}
    adjacencies = []
    for first_id, second_id, orientation in (
        ('living', 'kitchen', 'V'), ('master', 'study', 'V'), ('study', 'bath', 'V'),
        ('living', 'master', 'H'), ('living', 'study', 'H'),
        ('kitchen', 'study', 'H'), ('kitchen', 'bath', 'H'),
    ):
        axis = 1 if orientation == 'H' else 0
        tangent = 1 - axis
        first, second = sorted((by_id[first_id], by_id[second_id]), key=lambda bounds: bounds[axis])
        adjacencies.append(dict(
            room_ids=[first_id, second_id], wall_orientation=orientation,
            wall_line_m=round((first[axis + 2] + second[axis]) / 2, 3),
            overlap_interval_m=[max(first[tangent], second[tangent]),
                                min(first[tangent + 2], second[tangent + 2])]))
    geometry = dict(
        source='synthetic_hand_authored_opencv_replay_v1',
        image_sha256=hashlib.sha256(image_path.read_bytes()).hexdigest(),
        image_size_px=[width, height], opencv_wall_evidence=wall_evidence,
        wall_lines_px=dict(horizontal=horizontal, vertical=vertical),
        room_evidence=report['room_evidence'],
        floor_plan=dict(rooms=raw_rooms, topology_adjacencies=adjacencies,
                        image_input=dict(scale_m_per_pixel=scale)))
    fixtures.mkdir(parents=True, exist_ok=True)
    save(fixtures / 'synthetic_apartment_observation.json', observation)
    save(fixtures / 'synthetic_apartment_geometry.json', geometry)
    print(json.dumps(dict(image_size_px=[width, height], opencv=wall_evidence,
                         room_count=len(plan['rooms'])), indent=2))


if __name__ == '__main__':
    main()
