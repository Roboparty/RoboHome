"""Open saved surfaces may prove contact; volume collisions use recorded proxies."""
import copy
import unittest
from engine import geometry_validation as geometry
from engine.tests.test_geometry_validation import box, entity


class TriangleContactIntegrationTests(unittest.TestCase):
    def audit(self, missing_parent_bottom=False, missing_child_top=False, half_top=False):
        parent = box('table', [0, 0, 0], [2, 2, 1], 'table')
        child = box('cup', [.5, .5, 1], [1.5, 1.5, 2], 'cup')
        if missing_parent_bottom:
            parent['triangles'] = parent['triangles'][2:]
        if missing_child_top:
            child['triangles'] = child['triangles'][:2] + child['triangles'][4:]
        if half_top:
            del parent['triangles'][0 if missing_parent_bottom else 2]
        rows = [entity('table', [0, 0, 0], [2, 2, 1]),
                entity('cup', [.5, .5, 1], [1.5, 1.5, 2], 'table')]
        floor = box('floor', [-5, -5, -.2], [5, 5, 0])
        return geometry.audit_meshes(dict(entities=rows),
            dict(world_vertices=True, meshes=[floor, parent, child]), {})

    def test_open_parent_bottom_does_not_prevent_measured_contact(self):
        result = self.audit(missing_parent_bottom=True)
        cup = next(row for row in result['contact_checks'] if row['entity_id'] == 'cup')
        self.assertTrue(cup['complete'], result)
        self.assertTrue(cup['passed'], result)
        # The open table is capped; capping must not create a false collision
        # with the cup resting on it.
        self.assertTrue(result['entity_checks']['table']['solid_complete'])
        self.assertTrue(result['entity_readbacks']['table']['collision_proxies'])
        self.assertTrue(result['complete'], result)
        self.assertTrue(result['geometry_passed'], result['diagnostics'])

    def test_open_child_top_does_not_prevent_its_measured_bottom_contact(self):
        result = self.audit(missing_child_top=True)
        cup = next(row for row in result['contact_checks'] if row['entity_id'] == 'cup')
        self.assertTrue(cup['complete'], result)
        self.assertTrue(cup['passed'], result)
        self.assertTrue(result['entity_checks']['cup']['solid_complete'])
        self.assertTrue(result['entity_readbacks']['cup']['collision_proxies'])
        self.assertTrue(result['geometry_passed'], result['diagnostics'])

    def test_actual_support_hole_is_reported_in_measured_contact(self):
        result = self.audit(missing_parent_bottom=True, half_top=True)
        cup = next(row for row in result['contact_checks'] if row['entity_id'] == 'cup')
        self.assertTrue(cup['complete'], result)
        self.assertFalse(cup['passed'], result)
        self.assertGreater(cup['unsupported_area_m2'], .1)
        self.assertFalse(result['geometry_passed'])


if __name__ == '__main__':
    unittest.main()
