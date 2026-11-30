"""A generic sink slot may bind to the native 'bathroom_sink' category; other categories stay rejected."""

from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from room_program import _binding_transition_fields  # noqa: E402


def _slot(**over):
    row = dict(entity_id='bathroom_sink', room_id='bath', role='sink', procedural_kind='bath_sink',
               category='sink', asset_id='request:unbound', layout_slot_id='sink')
    row.update(over)
    return row


def _bound(category, **over):
    row = dict(entity_id='bathroom_sink', room_id='bath', role='sink', binding_semantic_key='sink',
               category=category, asset_id='hssd:objects/2/aaaa', asset_sha256='a' * 64,
               runtime_sha256='b' * 64, canonical_path=_fixture_path('canon/x.glb'), runtime_path=_fixture_path('run/x.glb'),
               dimensions_m=[0.5, 0.4, 0.2], source_dimensions_m=[0.5, 0.4, 0.2], uniform_scale=1.0,
               layout_slot_id='sink')
    row.update(over)
    return row


MANIFEST = {'fixed_layout_real_asset_binding': {'binding_phase': 'final', 'final_binding_passed': True,
            'uniform_scale_only': True, 'preserve_source_materials': True}}


class SinkSourceCategoryTests(unittest.TestCase):
    def test_generic_sink_accepts_bathroom_sink(self):
        self.assertIn('category', _binding_transition_fields(_slot(), _bound('bathroom_sink'), MANIFEST))

    def test_generic_sink_accepts_plain_sink(self):
        self.assertIn('category', _binding_transition_fields(_slot(), _bound('sink'), MANIFEST))

    def test_slot_without_category_accepts_bathroom_sink(self):
        self.assertIn('category', _binding_transition_fields(_slot(category=None), _bound('bathroom_sink'), MANIFEST))

    def test_unrelated_category_is_rejected(self):
        self.assertEqual(_binding_transition_fields(_slot(), _bound('toilet'), MANIFEST), ())

    def test_similar_label_is_rejected(self):
        self.assertEqual(_binding_transition_fields(_slot(), _bound('sink_cabinet'), MANIFEST), ())

    def test_authored_subtype_stays_exact(self):
        self.assertEqual(_binding_transition_fields(_slot(category='kitchen_sink'),
                                                    _bound('bathroom_sink'), MANIFEST), ())

    def test_kitchen_sink_kind_keeps_its_semantic(self):
        self.assertEqual(_binding_transition_fields(_slot(procedural_kind='kitchen_sink', category=None),
                                                    _bound('bathroom_sink'), MANIFEST), ())


if __name__ == '__main__':
    unittest.main()
