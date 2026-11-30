"""Task 021: printed metric evidence, image input and reproducible sample plans."""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

import floorplan_image as floorplan


ROOT = (Path(__file__).resolve().parents[1] / 'src')
CORPUS = ROOT.parent / 'examples/floorplan/synthetic_apartment.json'


class AutoScaleTests(unittest.TestCase):
    def observation(self):
        return {
            'rooms': [
                {'label': '主卧', 'room_type': 'bedroom',
                 'bbox_1000': [100, 100, 400, 500], 'confidence': .95},
                {'label': '客厅', 'room_type': 'living_room',
                 'bbox_1000': [400, 100, 800, 500], 'confidence': .95},
            ],
            'dimension_labels': [
                {'text': '3000 mm', 'line_1000': [[100, 50], [400, 50]], 'confidence': .95},
                {'text': '4 m', 'line_1000': [[400, 50], [800, 50]], 'confidence': .95},
            ],
        }

    def build(self, observation, scale=None, **kwargs):
        return floorplan.build_floorplan_plan(
            observation, image_size=(1000, 1000), scale_m_per_pixel=scale, **kwargs)

    def test_consistent_dimensions_are_adopted_automatically(self):
        plan, report = self.build(self.observation())
        self.assertAlmostEqual(plan['image_input']['scale_m_per_pixel'], .01)
        self.assertEqual(report['scale_source'], 'auto_dimension_text')
        self.assertEqual(plan['image_input']['scale_source'], report['scale_source'])
        self.assertFalse(report['scale_requires_user_confirmation'])
        self.assertEqual(report['inferred_scale_candidates_m_per_pixel'], [.01, .01])
        self.assertEqual(report['scale_estimation']['spread_fraction'], 0)

    def test_dimension_thousands_grouping_and_decimal_comma(self):
        for texts in (('3,000 mm', '4,000 mm'), ('3,0 m', '4,0 m')):
            with self.subTest(texts=texts):
                observation = self.observation()
                for row, text in zip(observation['dimension_labels'], texts):
                    row['text'] = text
                _, report = self.build(observation)
                self.assertAlmostEqual(report['scale_m_per_pixel'], .01)

    def test_area_units_use_snapped_room_bounds(self):
        for unit in ('m²', '㎡', '平方米', 'm^2'):
            with self.subTest(unit=unit):
                observation = self.observation()
                observation['dimension_labels'] = []
                observation['rooms'][0]['area_text'] = '12.0 ' + unit
                observation['rooms'][1]['area_text'] = '16.0 ' + unit
                observation['rooms'][0]['bbox_1000'] = [104, 104, 396, 496]
                observation['rooms'][1]['bbox_1000'] = [404, 104, 796, 496]
                _, report = self.build(observation, horizontal_lines=[100, 500],
                                       vertical_lines=[100, 400, 800])
                self.assertEqual(report['scale_source'], 'auto_area_text')
                self.assertAlmostEqual(report['scale_m_per_pixel'], .01)
                self.assertEqual(report['area_evidence'][0]['pixel_area_px2'], 120000)

    def test_consistent_dimension_and_area_text(self):
        observation = self.observation()
        for room, area in zip(observation['rooms'], (12, 16)):
            room['area_text'] = f'{area} m²'
        _, report = self.build(observation)
        self.assertEqual(report['scale_source'], 'auto_dimension_and_area_text')
        self.assertEqual(report['scale_estimation']['candidate_count'], 4)

    def test_conflicting_sources_require_confirmation(self):
        observation = self.observation()
        for room, area in zip(observation['rooms'], (48, 64)):
            room['area_text'] = f'{area} m²'
        with self.assertRaisesRegex(floorplan.FloorplanScaleConfirmationRequired,
                                    'inconsistent.*--floorplan-scale-m-per-pixel') as raised:
            self.build(observation)
        draft = raised.exception.draft
        self.assertTrue(draft['scale_requires_user_confirmation'])
        self.assertGreater(draft['scale_estimation']['source_median_difference_fraction'], .1)
        self.assertEqual(len(draft['area_evidence']), 2)
        self.assertEqual(len(draft['inferred_scale_candidates_m_per_pixel']), 4)

    def test_single_candidate_requires_confirmation(self):
        observation = self.observation()
        observation['dimension_labels'].pop()
        with self.assertRaisesRegex(floorplan.FloorplanScaleConfirmationRequired,
                                    'insufficient') as raised:
            self.build(observation)
        self.assertEqual(raised.exception.draft['scale_estimation']['candidate_count'], 1)

    def test_user_scale_wins_and_records_relative_deviation(self):
        plan, report = self.build(self.observation(), .012)
        self.assertEqual(report['scale_source'], 'user_confirmed')
        self.assertEqual(plan['image_input']['scale_m_per_pixel'], .012)
        self.assertAlmostEqual(report['user_scale_deviation_fraction'], .2)
        self.assertAlmostEqual(report['inferred_scale_m_per_pixel'], .01)
        self.assertEqual(plan['rooms'][0]['bounds_m'], [0, 0, 3.6, 4.8])

    def test_non_square_image_room_and_window_coordinates(self):
        observation = self.observation()
        observation['windows'] = [{'bbox_1000': [150, 90, 350, 110], 'confidence': .95}]
        plan, _ = floorplan.build_floorplan_plan(
            observation, image_size=(1000, 600), scale_m_per_pixel=.01)
        self.assertEqual(plan['rooms'][0]['bounds_m'], [0, 0, 3, 2.4])
        self.assertEqual(plan['window_input_candidates'][0]['side'], 'N')
        self.assertEqual(plan['window_input_candidates'][0]['wall_line_m'], 2.4)

    def test_user_scale_also_wins_over_inconsistent_evidence(self):
        observation = self.observation()
        observation['dimension_labels'][1]['text'] = '8 m'
        _, report = self.build(observation, .012)
        self.assertEqual(report['scale_source'], 'user_confirmed')
        self.assertFalse(report['scale_estimation']['accepted'])
        self.assertIsNotNone(report['user_scale_deviation_fraction'])

    def test_even_candidate_count_uses_arithmetic_median(self):
        observation = self.observation()
        observation['dimension_labels'][1]['text'] = '4.2 m'
        _, report = self.build(observation)
        self.assertAlmostEqual(report['scale_m_per_pixel'], .01025)

    def test_invalid_or_low_confidence_text_does_not_supply_scale(self):
        for text in ('12', '0 m²', '-12 m²', 'nan m²', '12 ft²', '12 m² extra'):
            with self.subTest(text=text):
                observation = self.observation()
                observation['dimension_labels'][1]['confidence'] = .5
                for room in observation['rooms']:
                    room['area_text'] = text
                with self.assertRaises(floorplan.FloorplanScaleConfirmationRequired):
                    self.build(observation)

    def test_cross_source_check_can_reject_low_overall_spread(self):
        observation = self.observation()
        observation['dimension_labels'] = observation['dimension_labels'][:1]
        observation['rooms'][0]['area_text'] = '14.625792 m²'  # scale .01104
        with self.assertRaises(floorplan.FloorplanScaleConfirmationRequired) as raised:
            self.build(observation)
        self.assertLess(raised.exception.draft['scale_estimation']['spread_fraction'], .1)
        self.assertGreater(raised.exception.draft['scale_estimation'][
            'source_median_difference_fraction'], .1)

    def test_prepare_persists_rejected_draft_before_scene_creation(self):
        import build_native_shell_case as shell
        observation = self.observation()
        observation['dimension_labels'].pop()
        with tempfile.TemporaryDirectory() as directory:
            engine = Path(directory)
            image = engine / 'sample.png'
            Image.new('RGB', (1000, 1000), 'white').save(image)
            model = engine / 'model'
            model.mkdir()
            (model / 'config.json').write_text('{}')
            args = SimpleNamespace(engine=engine, case=engine / 'case', prompt_file=None,
                                   description='', floorplan_image=image, vlm_model=model,
                                   floorplan_scale_m_per_pixel=None, gpu='0')
            with patch.object(shell, 'DEFAULT_ENGINE', engine), patch.object(
                    floorplan, '_wall_lines', return_value=(1000, 1000, [], [], {})), patch.object(
                    floorplan, '_observe_floorplan', return_value=observation):
                result = shell.prepare(args)
            self.assertEqual(result['status'], 'failed')
            self.assertIn('--floorplan-scale-m-per-pixel', result['error'])
            draft = json.loads((args.case / 'floorplan_draft.json').read_text())
            self.assertEqual(draft['scale_estimation']['rejection_reason'], 'insufficient_candidates')
            self.assertFalse((args.case / 'layout/fullhome_asset_v16_000').exists())

    def test_png_uses_the_same_rgb_image_for_opencv_and_qwen(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image_path, model = root / 'plan.PNG', root / 'model'
            Image.new('RGBA', (1000, 600), (0, 0, 0, 0)).save(image_path)
            model.mkdir()
            (model / 'config.json').write_text('{}')
            seen = []

            def walls(image):
                self.assertEqual(image.mode, 'RGB')
                self.assertEqual(image.size, (1000, 600))
                self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
                seen.append(image)
                return 1000, 600, [], [], {}

            def observe(image, **kwargs):
                self.assertIs(image, seen[0])
                return self.observation()

            with patch.object(floorplan, '_wall_lines', side_effect=walls), patch.object(
                    floorplan, '_observe_floorplan', side_effect=observe):
                plan, report = floorplan.extract_floorplan_from_jpg(
                    image_path, model_path=model, scale_m_per_pixel=None)
            self.assertEqual(report['image_size_px'], [1000, 600])
            self.assertEqual(report['scale_source'], 'auto_dimension_text')
            self.assertEqual(plan['plan_id'], 'png_plan')


class SampleFloorplanTests(unittest.TestCase):
    def renderer(self):
        return importlib.import_module('tools.floorplan.render_sample_floorplan')

    def test_generated_area_observations_match_truth_within_two_percent(self):
        renderer = self.renderer()
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'sample.jpg'
            truth = renderer.render_sample_floorplan(CORPUS, output, plan_index=0)
            self.assertEqual(json.loads(output.with_suffix('.truth.json').read_text()), truth)
            width, height = truth['image_size_px']
            observation = {'rooms': []}
            for room in truth['rooms']:
                x0, y0, x1, y1 = room['bounds_px']
                observation['rooms'].append(dict(
                    label=room['label'], room_type=(
                        'bedroom' if 'bedroom' in room['room_type'] else room['room_type']),
                    bbox_1000=[x0 / width * 1000, y0 / height * 1000,
                               x1 / width * 1000, y1 / height * 1000],
                    area_text=room['area_text'], confidence=.95))
            with patch.object(floorplan, '_observe_floorplan', return_value=observation), \
                    patch.object(floorplan, '_wall_lines', return_value=(width, height, [], [], {})):
                model = Path(directory) / 'model'
                model.mkdir()
                (model / 'config.json').write_text('{}')
                _, report = floorplan.extract_floorplan_from_jpg(
                    output, model_path=model, scale_m_per_pixel=None)
            self.assertEqual(report['scale_source'], 'auto_area_text')
            self.assertLess(abs(report['scale_m_per_pixel'] / truth['scale_m_per_pixel'] - 1), .02)
            self.assertLess(output.stat().st_size, 300000)
            original = json.loads(CORPUS.read_text())['plans'][0]
            self.assertEqual([r['bounds_m'] for r in truth['rooms']],
                             [r['bounds_m'] for r in original['rooms']])
            self.assertTrue(all('mm' in d['text'] for d in truth['dimension_labels']))
            self.assertEqual(truth['opening_symbol_counts'], {'doors': 4, 'windows': 3})

    def test_plan_id_selection_reproducibility_and_english_fallback(self):
        renderer = self.renderer()
        with tempfile.TemporaryDirectory() as directory, patch.object(
                renderer, '_find_chinese_font', return_value=None):
            output = Path(directory) / 'sample.jpg'
            plan_id = json.loads(CORPUS.read_text())['plans'][0]['plan_id']
            first = renderer.render_sample_floorplan(CORPUS, output, plan_id=plan_id)
            first_bytes = output.read_bytes()
            second = renderer.render_sample_floorplan(CORPUS, output, plan_index=0)
            self.assertEqual(first, second)
            self.assertEqual(first_bytes, output.read_bytes())
            self.assertTrue(first['english_label_fallback'])
            self.assertTrue(all(r['label'].isascii() for r in first['rooms']))

    def test_sample_png_can_prepare_a_connected_native_shell_without_user_scale(self):
        import build_native_shell_case as shell
        with tempfile.TemporaryDirectory() as directory:
            engine = Path(directory)
            (engine / 'source').symlink_to(ROOT / 'engine/source', target_is_directory=True)
            jpg = engine / 'sample.jpg'
            truth = self.renderer().render_sample_floorplan(CORPUS, jpg, plan_index=0)
            png = engine / 'sample.png'
            with Image.open(jpg) as source:
                source.save(png)
            width, height = truth['image_size_px']
            observation = {'rooms': []}
            for room in truth['rooms']:
                x0, y0, x1, y1 = room['bounds_px']
                observation['rooms'].append(dict(
                    label=room['label'], room_type=(
                        'bedroom' if 'bedroom' in room['room_type'] else room['room_type']),
                    bbox_1000=[x0 / width * 1000, y0 / height * 1000,
                               x1 / width * 1000, y1 / height * 1000],
                    area_text=room['area_text'], confidence=.95))
            model = engine / 'model'
            model.mkdir()
            (model / 'config.json').write_text('{}')
            args = SimpleNamespace(engine=engine, case=engine / 'case', prompt_file=None,
                                   description='', floorplan_image=png, vlm_model=model,
                                   floorplan_scale_m_per_pixel=None, gpu='0', seed=21,
                                   rootfs=None, execute=False)
            with patch.object(shell, 'DEFAULT_ENGINE', engine), patch.dict(os.environ), \
                    patch.object(sys, 'path', sys.path.copy()), \
                    patch.object(sys, 'dont_write_bytecode', True), \
                    patch.object(floorplan, '_wall_lines', return_value=(width, height, [], [], {})), \
                    patch.object(floorplan, '_observe_floorplan', return_value=observation):
                result = shell.prepare(args)
            self.assertEqual(result['status'], 'prepared', result.get('error'))
            self.assertEqual(len(result['connectivity']['connected_room_ids']), len(truth['rooms']))
            selection = json.loads((args.case / 'scene_input.json').read_text())['selection']
            self.assertEqual(selection['input_kind'], 'png')
            self.assertEqual(selection['floorplan_image_report']['scale_source'], 'auto_area_text')


if __name__ == '__main__':
    unittest.main()
