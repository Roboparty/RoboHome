import copy
import unittest

from engine.support_contract import authored_support_parent, DERIVED_RUG_HEIGHT_TOLERANCE_M

RUG = dict(entity_id='rug', role='rug', room_id='r', asset_id='a', asset_sha256='b' * 64, runtime_sha256='c' * 64,
           canonical_transform=[1] * 16)


def row(base_z, translation, surface_z, original=0.):
    return dict(entity_id='table', room_id='r', support_entity_id='rug', base_z_m=base_z,
                derived_support_relation=dict(source='actual_floor_cover_mesh_and_furniture_bottom_contacts', stage='joint_search_before_freeze',
                                              authored_support_parent_entity_id=None, added_support_parent_entity_id='rug',
                                              original_task_relations_retained=True, original_floor_height_m=original,
                                              vertical_translation_m=translation),
                selected_support_surface=dict(status='measured', source_region_modified=False, parent_entity_id='rug', parent_asset_id='a',
                                              evidence_sha256='d' * 64, surface_z_world_m=surface_z,
                                              parent_source_identity=dict(asset_id='a', asset_sha256='b' * 64, runtime_sha256='c' * 64,
                                                                          canonical_transform=[1] * 16)))


def check(r):
    return authored_support_parent(r, {'rug': RUG, 'table': r}, verify_evidence=False)


class DerivedRugHeight(unittest.TestCase):
    def test_the_tolerance_is_the_contact_tolerance(self):
        self.assertEqual(DERIVED_RUG_HEIGHT_TOLERANCE_M, 1e-5)

    def test_a_micrometre_between_the_measured_plane_and_the_saved_top_is_accepted(self):
        # real case: translation 0.0199988 m (measured), base and surface 0.0200000 m (saved)
        self.assertIsNone(check(row(0.020000000880079118, 0.01999876222105488, 0.019999999552965164)))

    def test_a_real_height_error_is_still_rejected(self):
        for bad in (row(0.0201, 0.0199988, 0.0201), row(0.02, 0.0199988, 0.0201), row(0.02, 0.02, 0.02, original=0.001)):
            with self.assertRaisesRegex(ValueError, 'Derived rug height differs'):
                check(bad)

    def test_a_negative_translation_is_still_rejected(self):
        with self.assertRaises(ValueError):
            check(row(0.0, -0.0000001, 0.0))


if __name__ == '__main__':
    unittest.main()
