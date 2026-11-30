import unittest
from engine.search_bridge import compile_search_request
from engine.tests.test_feedback import inputs


class SearchBridgeTests(unittest.TestCase):
    def test_reservations_are_explicit_and_idempotent(self):
        manifest, request, _ = inputs()
        config = {'wholehouse': {'room_policy': {'search_reservations': [
            {'room_id': 'living', 'bounds_xy_m': [1, 1, 2, 2], 'purpose': 'approach'}]}},
            'priors': {'reservations': [
                {'support_entity_id': 'table', 'bounds_xy_m': [-.1, -.1, .1, .1], 'purpose': 'target'}]}}
        out = compile_search_request(request, config, manifest)
        self.assertEqual(len(out['search_constraints']['reservations']), 2)
        self.assertEqual(compile_search_request(out, config, manifest), out)
        self.assertNotIn('search_constraints', request)

    def test_geometry_free_reservation_is_rejected(self):
        manifest, request, _ = inputs()
        config = {'wholehouse': {'room_policy': {'search_reservations': [
            {'room_id': 'living', 'purpose': 'approach'}]}}}
        with self.assertRaisesRegex(ValueError, 'bounds_xy_m'):
            compile_search_request(request, config, manifest)
