"""Task 024: tolerate individual VLM evidence errors and retain observations."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

import floorplan_image as floorplan


def observation():
    return {
        'rooms': [
            {'label': '卧室', 'room_type': 'bedroom',
             'bbox_1000': [100, 100, 400, 500], 'confidence': .95},
            {'label': '客厅', 'room_type': 'living_room',
             'bbox_1000': [400, 100, 800, 500], 'confidence': .95},
        ],
        'doors': [{'bbox_1000': [390, 200, 410, 300], 'confidence': .9}],
        'windows': [{'bbox_1000': [150, 90, 350, 110], 'confidence': .9}],
        'dimension_labels': [
            {'text': '3000 mm', 'line_1000': [[100, 50], [400, 50]], 'confidence': .95},
            {'text': '4000 mm', 'line_1000': [[400, 50], [800, 50]], 'confidence': .95},
        ],
        'notes': [],
    }


class EvidenceTests(unittest.TestCase):
    def build(self, value, scale=.01):
        return floorplan.build_floorplan_plan(
            value, image_size=(1000, 1000), scale_m_per_pixel=scale)

    def test_flat_dimension_line(self):
        value = observation()
        value['dimension_labels'][0]['line_1000'] = [100, 50, 400, 50]
        _, report = self.build(value, None)
        self.assertEqual(report['dimension_evidence'][0]['line_1000'], [[100, 50], [400, 50]])
        self.assertEqual(report['scale_source'], 'auto_dimension_text')

    def test_dictionary_boxes_for_each_evidence_type(self):
        for kind in ('rooms', 'doors', 'windows'):
            with self.subTest(kind=kind):
                value = observation()
                box = value[kind][0]['bbox_1000']
                value[kind][0]['bbox_1000'] = dict(zip(('left', 'top', 'right', 'bottom'), box))
                plan, report = self.build(value)
                rows = report['room_evidence'] if kind == 'rooms' else plan['image_semantic_candidates'][kind]
                self.assertEqual(rows[0]['bbox_1000'], box)

    def test_numeric_string_confidence_for_each_evidence_type(self):
        for kind in ('rooms', 'doors', 'windows', 'dimension_labels'):
            with self.subTest(kind=kind):
                value = observation()
                value[kind][0]['confidence'] = '0.95'
                plan, report = self.build(value)
                rows = (report['room_evidence'] if kind == 'rooms' else
                        report['dimension_evidence'] if kind == 'dimension_labels' else
                        plan['image_semantic_candidates'][kind])
                self.assertEqual(rows[0]['confidence'], .95)

    def test_missing_confidence_defaults_without_bypassing_safety_thresholds(self):
        for kind in ('doors', 'windows', 'dimension_labels'):
            with self.subTest(kind=kind):
                value = observation()
                del value[kind][0]['confidence']
                plan, report = self.build(value)
                rows = (report['dimension_evidence'] if kind == 'dimension_labels' else
                        plan['image_semantic_candidates'][kind])
                self.assertEqual(rows[0]['confidence'], .5)
                self.assertTrue(rows[0]['confidence_defaulted'])
                if kind == 'dimension_labels':
                    self.assertIsNone(rows[0]['inferred_scale_m_per_pixel'])
                if kind == 'windows':
                    self.assertEqual(plan['window_input_candidates'], [])
        value = observation()
        del value['rooms'][0]['confidence']
        normalized, rejected = floorplan._normalize_observation(value)
        self.assertEqual(rejected, [])
        self.assertEqual(normalized['rooms'][0]['confidence'], .5)
        self.assertTrue(normalized['rooms'][0]['confidence_defaulted'])
        with self.assertRaisesRegex(floorplan.FloorplanImageError, 'confidence is too low'):
            self.build(value)

    def test_bad_rows_are_skipped_with_original_index_and_fragment(self):
        for kind in ('rooms', 'doors', 'windows', 'dimension_labels'):
            for bad_row in (None, {'confidence': 'not-a-number'},
                            {'bbox_1000': [0, 0, 0, 2], 'confidence': True}):
                with self.subTest(kind=kind, row=bad_row):
                    value = observation()
                    value[kind].insert(0, bad_row)
                    original = copy.deepcopy(value)
                    plan, report = self.build(value)
                    self.assertEqual(value, original)
                    self.assertEqual(len(plan['rooms']), 2)
                    self.assertEqual(len(report['rejected_evidence']), 1)
                    rejected = report['rejected_evidence'][0]
                    self.assertEqual(rejected['type'], kind)
                    self.assertEqual(rejected['index'], 0)
                    self.assertTrue(rejected['reason'])
                    self.assertEqual(json.loads(rejected['raw_fragment']), bad_row)

    def test_invalid_coordinates_and_confidences_are_rejected(self):
        for kind in ('rooms', 'doors', 'windows', 'dimension_labels'):
            for bad in ('NaN', 'inf', '-0.1', '1.1', None, True):
                with self.subTest(kind=kind, confidence=bad):
                    value = observation()
                    value[kind][0]['confidence'] = bad
                    _, report = self.build(value)
                    self.assertEqual(report['rejected_evidence'][0]['type'], kind)
        for line in ([0, 1, 2], [[0, 0], [1001, 0]], [[0, 0], [float('nan'), 0]]):
            with self.subTest(line=line):
                value = observation()
                value['dimension_labels'][0]['line_1000'] = line
                _, report = self.build(value)
                self.assertEqual(len(report['rejected_evidence']), 1)

    def test_mm_dimension_text_variants(self):
        for text in ('7065 mm', '7,065mm'):
            with self.subTest(text=text):
                value = observation()
                value['dimension_labels'][0]['text'] = text
                _, report = self.build(value)
                self.assertAlmostEqual(report['dimension_evidence'][0][
                    'inferred_scale_m_per_pixel'], 7.065 / 300)

    def test_bare_number_uses_other_mm_label_even_when_it_appears_later(self):
        value = observation()
        value['dimension_labels'][0]['text'] = '3000'
        _, report = self.build(value, None)
        self.assertEqual(report['scale_source'], 'auto_dimension_text')
        self.assertEqual(report['rejected_evidence'], [])

    def test_bare_number_requires_explicit_mm_context(self):
        for field, text in (('notes', ['All dimensions are in mm']),
                            ('notes', ['All dimensions are mm']),
                            ('legend', 'Dimensions: mm'),
                            ('notes', ['尺寸单位：mm']), ('legend', '单位为 mm'),
                            ('legend', {'dimension_unit': 'mm'})):
            with self.subTest(field=field, text=text):
                value = observation()
                for row in value['dimension_labels']:
                    row['text'] = row['text'].replace(' mm', '')
                value[field] = text
                _, report = self.build(value, None)
                self.assertEqual(report['scale_source'], 'auto_dimension_text')

    def test_model_cannot_supply_internal_unit_inference_flag(self):
        value = observation()
        for row, text in zip(value['dimension_labels'], ('3000.0', '4000.0')):
            row['text'] = text
            row['unit_assumed_mm'] = True
        with self.assertRaises(floorplan.FloorplanScaleConfirmationRequired):
            self.build(value, None)

    def test_bare_number_without_mm_context_is_rejected(self):
        for other_text in ('4 m', '400 cm', '4 m²'):
            with self.subTest(other_text=other_text):
                value = observation()
                value['dimension_labels'][0]['text'] = '7065'
                value['dimension_labels'][1]['text'] = other_text
                value['rooms'][0]['area_text'] = '20.8 m²'
                _, report = self.build(value)
                self.assertEqual(report['rejected_evidence'][0]['type'], 'dimension_labels')
                self.assertIn('mm', report['rejected_evidence'][0]['reason'])
                self.assertNotIn('7065', [row['text'] for row in report['dimension_evidence']])

    def test_overall_structure_still_fails(self):
        for value in ([], None, {}, {'rooms': {}}, {'rooms': []},
                      {'rooms': [None, {'room_type': 'bedroom'}]}):
            with self.subTest(value=value), self.assertRaises(floorplan.FloorplanImageError):
                self.build(value)
        for field in ('doors', 'windows', 'dimension_labels'):
            value = observation()
            value[field] = {}
            with self.subTest(field=field), self.assertRaises(floorplan.FloorplanImageError):
                self.build(value)
        for value in ([], [observation()], 'text', 1):
            with self.subTest(root=value), self.assertRaises(floorplan.FloorplanImageError):
                floorplan._json_object(json.dumps(value))

    def test_rejections_are_also_present_in_scale_confirmation_draft(self):
        value = observation()
        value['dimension_labels'][0]['confidence'] = 'bad'
        with self.assertRaises(floorplan.FloorplanScaleConfirmationRequired) as raised:
            self.build(value, None)
        self.assertEqual(raised.exception.draft['rejected_evidence'][0]['index'], 0)
        self.assertEqual(raised.exception.draft['scale_estimation']['candidate_count'], 1)


class ObservationIOTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.image = self.root / 'plan.png'
        Image.new('RGB', (1000, 1000), 'white').save(self.image)
        self.model = self.root / 'Qwen3-VL-32B'
        self.model.mkdir()
        (self.model / 'config.json').write_text('{}')
        (self.model / 'chat_template.json').write_text('{"chat_template":"template"}')
        self.artifacts = self.root / 'case'
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {'RHG_FLOORPLAN_OBSERVATION_CACHE': ''}).start()
        patch.object(floorplan, '_wall_lines', return_value=(1000, 1000, [], [], {})).start()

    def extract(self, **kwargs):
        return floorplan.extract_floorplan_from_jpg(
            self.image, model_path=self.model, scale_m_per_pixel=kwargs.pop('scale', .01),
            artifact_dir=self.artifacts, **kwargs)

    def mock_model_response(self, raw):
        # Exercise the real observer and its parsing/archive order without a GPU.
        inputs = MagicMock()
        inputs.to.return_value = inputs
        inputs.keys.return_value = []
        inputs.__getitem__.return_value = SimpleNamespace(shape=(1, 1))
        processor = MagicMock()
        processor.return_value = inputs
        processor.batch_decode.return_value = [raw]
        transformers = SimpleNamespace(**{
            name: MagicMock() for name in ('AutoTokenizer', 'Qwen2VLImageProcessor',
                                          'Qwen3VLForConditionalGeneration',
                                          'Qwen3VLVideoProcessor')})
        transformers.Qwen3VLProcessor = MagicMock(return_value=processor)
        torch = MagicMock()
        torch.cuda.is_available.return_value = False
        patch.dict(sys.modules, {'torch': torch, 'transformers': transformers}).start()
        return transformers

    def test_archives_exact_raw_text_and_parsed_json(self):
        raw = '```json\n' + json.dumps(observation(), ensure_ascii=False) + '\n```\n'
        self.mock_model_response(raw)
        _, report = self.extract()
        self.assertEqual(report['observation_cache'], 'disabled')
        self.assertEqual((self.artifacts / 'floorplan_vlm_raw.txt').read_text(), raw)
        self.assertEqual(json.loads((self.artifacts / 'floorplan_vlm_observation.json').read_text()),
                         observation())

    def test_default_artifact_directory_is_beside_image(self):
        raw = json.dumps(observation())
        self.mock_model_response(raw)
        floorplan.extract_floorplan_from_jpg(
            self.image, model_path=self.model, scale_m_per_pixel=.01)
        self.assertEqual((self.image.parent / 'floorplan_vlm_raw.txt').read_text(), raw)
        self.assertTrue((self.image.parent / 'floorplan_vlm_observation.json').is_file())

    def test_shell_forwards_case_directory_and_keeps_outputs_on_scale_failure(self):
        import build_native_shell_case as shell
        value = observation()
        value['dimension_labels'].pop()
        raw = json.dumps(value)
        self.mock_model_response(raw)
        args = SimpleNamespace(engine=self.root, case=self.artifacts, prompt_file=None,
                               description='', floorplan_image=self.image, vlm_model=self.model,
                               floorplan_scale_m_per_pixel=None, gpu='0')
        with patch.object(shell, 'DEFAULT_ENGINE', self.root):
            result = shell.prepare(args)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('--floorplan-scale-m-per-pixel', result['error'])
        self.assertEqual((self.artifacts / 'floorplan_vlm_raw.txt').read_text(), raw)
        self.assertEqual(json.loads((self.artifacts / 'floorplan_vlm_observation.json').read_text()), value)
        self.assertTrue((self.artifacts / 'floorplan_draft.json').is_file())

    def test_raw_is_written_before_parsing_failure_and_stale_json_is_removed(self):
        for raw in ('{broken JSON', '[]', json.dumps({'notes': []})):
            with self.subTest(raw=raw):
                self.artifacts.mkdir(exist_ok=True)
                parsed = self.artifacts / 'floorplan_vlm_observation.json'
                parsed.write_text('{"stale":true}')
                self.mock_model_response(raw)
                with self.assertRaises(floorplan.FloorplanImageError):
                    self.extract()
                self.assertEqual((self.artifacts / 'floorplan_vlm_raw.txt').read_text(), raw)
                if raw != json.dumps({'notes': []}):
                    self.assertFalse(parsed.exists())

    def test_raw_is_already_present_when_json_parser_is_called(self):
        raw = '{broken JSON'
        self.mock_model_response(raw)

        def fail_parse(response):
            self.assertEqual((self.artifacts / 'floorplan_vlm_raw.txt').read_text(), raw)
            self.assertEqual(response, raw)
            raise floorplan.FloorplanImageError('invalid JSON')

        with patch.object(floorplan, '_json_object', side_effect=fail_parse):
            with self.assertRaisesRegex(floorplan.FloorplanImageError, 'invalid JSON'):
                self.extract()

    def test_invalid_observation_does_not_publish_cache(self):
        cache = self.root / 'cache'
        os.environ['RHG_FLOORPLAN_OBSERVATION_CACHE'] = str(cache)
        for value in ({'notes': []}, {'rooms': [None]}, {'rooms': []}):
            with self.subTest(value=value):
                raw = json.dumps(value)
                self.mock_model_response(raw)
                with self.assertRaises(floorplan.FloorplanImageError):
                    self.extract()
                self.assertEqual((self.artifacts / 'floorplan_vlm_raw.txt').read_text(), raw)
                self.assertEqual(list(cache.glob('*.json')), [])

    def test_cache_hit_skips_model_and_restores_artifacts_and_rejections(self):
        cache = self.root / 'cache'
        os.environ['RHG_FLOORPLAN_OBSERVATION_CACHE'] = str(cache)
        value = observation()
        value['dimension_labels'].insert(0, {'confidence': 'bad'})
        raw = json.dumps(value, ensure_ascii=False)
        self.mock_model_response(raw)
        _, first = self.extract()
        self.assertEqual(first['observation_cache'], 'miss')
        self.artifacts = self.root / 'second_case'
        with patch.object(floorplan, '_observe_floorplan', side_effect=AssertionError('loaded model')):
            _, second = self.extract()
        self.assertEqual(second['observation_cache'], 'hit')
        self.assertEqual(second['rejected_evidence'], first['rejected_evidence'])
        self.assertEqual((self.artifacts / 'floorplan_vlm_raw.txt').read_text(), raw)
        self.assertEqual(json.loads((self.artifacts / 'floorplan_vlm_observation.json').read_text()), value)

    def test_cache_key_tracks_image_model_name_and_prompt_but_not_scale(self):
        os.environ['RHG_FLOORPLAN_OBSERVATION_CACHE'] = str(self.root / 'cache')
        with patch.object(floorplan, '_observe_floorplan', return_value=observation()) as observe:
            self.assertEqual(self.extract()[1]['observation_cache'], 'miss')
            self.assertEqual(self.extract(scale=.02)[1]['observation_cache'], 'hit')
            Image.new('RGB', (1000, 1000), 'black').save(self.image)
            self.assertEqual(self.extract()[1]['observation_cache'], 'miss')
            with patch.object(floorplan, '_PROMPT', floorplan._PROMPT + '\nextra'):
                self.assertEqual(self.extract()[1]['observation_cache'], 'miss')
            self.model = self.model.rename(self.root / 'another-model')
            self.assertEqual(self.extract()[1]['observation_cache'], 'miss')
        self.assertEqual(observe.call_count, 4)

    def test_cache_survives_scale_confirmation_and_records_status_in_draft(self):
        os.environ['RHG_FLOORPLAN_OBSERVATION_CACHE'] = str(self.root / 'cache')
        value = observation()
        value['dimension_labels'].pop()
        with patch.object(floorplan, '_observe_floorplan', return_value=value):
            with self.assertRaises(floorplan.FloorplanScaleConfirmationRequired) as raised:
                self.extract(scale=None)
        self.assertEqual(raised.exception.draft['observation_cache'], 'miss')
        with patch.object(floorplan, '_observe_floorplan', side_effect=AssertionError('loaded model')):
            _, report = self.extract()
        self.assertEqual(report['observation_cache'], 'hit')

    def test_invalid_cache_is_a_miss(self):
        cache = self.root / 'cache'
        os.environ['RHG_FLOORPLAN_OBSERVATION_CACHE'] = str(cache)
        with patch.object(floorplan, '_observe_floorplan', return_value=observation()):
            self.extract()
        cached_json, = cache.glob('*.json')
        cached_json.write_text('[]')
        with patch.object(floorplan, '_observe_floorplan', return_value=observation()) as observe:
            self.assertEqual(self.extract()[1]['observation_cache'], 'miss')
        observe.assert_called_once()


if __name__ == '__main__':
    unittest.main()
