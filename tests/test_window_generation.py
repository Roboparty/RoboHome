"""Plan generator with the window rules: windows of two saved apartments (rooms, doors and adjacencies as fixtures)."""
import copy
import importlib
import json
import os
import sys
import unittest
from pathlib import Path

HERE = (Path(__file__).resolve().parents[1] / 'src')
SG = HERE / 'engine/source/scripts/internal/scene_generation'
for path in (SG, HERE / 'engine/source/scripts/internal', HERE / 'engine/source', HERE / 'engine/supervisor_site'):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
os.environ.setdefault('RHG_WALL_HEIGHT_M', '3.0')
gen = importlib.import_module('rhg_task_contract_generate_v16_1p_procedural_pure')
import window_rules as wr

SOURCES = {name: HERE / ('plan_fixture_%s.json' % name) for name in ('house_b', 'house_d')}
# The two saved apartments are RPLAN-derived and are not distributed.
FIXTURES = {name: json.loads(path.read_text()) for name, path in SOURCES.items() if path.is_file()}


def windows_for(name, rules=True):
    plan = copy.deepcopy(FIXTURES[name])
    plan['windows'] = []
    old = gen.WINDOW_RULES_ENABLED
    gen.WINDOW_RULES_ENABLED = rules
    try:
        gen.add_exterior_windows(plan)
    finally:
        gen.WINDOW_RULES_ENABLED = old
    return plan


@unittest.skipUnless(len(FIXTURES) == len(SOURCES), 'RPLAN-derived fixtures are not distributed: '
                     + ', '.join(path.name for path in SOURCES.values()))
class Generated(unittest.TestCase):
    def test_every_room_with_a_required_window_meets_the_ratio(self):
        for name in FIXTURES:
            plan = windows_for(name)
            for rid, s in plan['window_rules']['rooms'].items():
                if wr.ROOM_RULES.get(s['kind'], {}).get('daylight') and s['window_count']:
                    self.assertTrue(s['daylight_ok'], (name, rid, s))
                if wr.ROOM_RULES.get(s['kind'], {}).get('vent') and s['window_count']:
                    self.assertTrue(s['ventilation_ok'], (name, rid, s))

    def test_the_old_fixed_windows_missed_the_ratio_in_these_apartments(self):
        for name in FIXTURES:
            plan = windows_for(name, rules=False)
            summary = {rid: wr.room_summary(r, [w for w in plan['windows'] if w['room_id'] == rid], 3.0, 0.2)
                       for rid, r in ((r['room_id'], r) for r in plan['rooms'])}
            self.assertTrue(any(s['window_count'] and not s['daylight_ok'] for s in summary.values()), name)

    def test_sill_heights_follow_the_room_kind(self):
        for name in FIXTURES:
            for w in windows_for(name)['windows']:
                kind = wr.kind_of(w['room_type'], w['room_id'])
                if kind == 'kitchen':
                    self.assertEqual(w['sill_height_m'], 1.05)
                elif kind == 'bathroom':
                    self.assertEqual(w['sill_height_m'], 1.5)
                elif kind != 'balcony':
                    self.assertEqual(w['sill_height_m'], 0.9)

    def test_living_room_window_is_wider_than_the_old_fixed_one(self):
        for name in FIXTURES:
            width = max(w['window_width_m'] for w in windows_for(name)['windows'] if w['room_id'] == 'living')
            self.assertGreater(width, 1.65)

    def test_bathroom_gets_a_frosted_ventilation_window_when_it_has_an_outside_wall(self):
        plan = windows_for('house_b')
        bath = [w for w in plan['windows'] if w['room_id'] == 'bath']
        self.assertEqual(len(bath), 1)
        self.assertEqual(bath[0]['glazing']['glass_finish'], 'frosted')
        self.assertEqual([w for w in windows_for('house_b', rules=False)['windows'] if w['room_id'] == 'bath'], [])

    def test_switching_the_rules_off_restores_the_previous_windows(self):
        plan = windows_for('house_b', rules=False)
        self.assertTrue(all(w['sill_height_m'] == 0.9 and w['head_height_m'] == 2.4 for w in plan['windows']))
        self.assertNotIn('window_rules', plan)
        self.assertTrue(all('glazing' not in w for w in plan['windows']))

    def test_openings_keep_piers_and_gaps(self):
        for name in FIXTURES:
            plan = windows_for(name)
            rooms = {r['room_id']: r for r in plan['rooms']}
            for w in plan['windows']:
                others = [tuple(o['window_interval_m']) for o in plan['windows'] if o is not w and o['room_id'] == w['room_id']
                          and o['wall_orientation'] == w['wall_orientation'] and abs(o['wall_line_m'] - w['wall_line_m']) < 0.28]
                others += [tuple(d['door_interval_m']) for d in plan['doors'] if w['room_id'] in d['room_ids'] and d['wall_orientation'] == w['wall_orientation']
                           and abs(d['wall_line_m'] - w['wall_line_m']) < 0.28]
                self.assertEqual(wr.geometry_problems(w, rooms[w['room_id']], others, 3.0), [], (name, w['window_id']))

    def test_a_provisional_low_wall_height_during_layout_does_not_change_the_windows(self):
        # the plan carries a wall height of 1.35 m while the windows are laid out; the real one (3.0 m) is applied afterwards
        for name in FIXTURES:
            low = copy.deepcopy(FIXTURES[name])
            low['windows'] = []
            low['wall_height_m'] = 1.35
            gen.add_exterior_windows(low)
            normal = windows_for(name)
            self.assertEqual([(w['window_id'], w['window_interval_m']) for w in low['windows']],
                             [(w['window_id'], w['window_interval_m']) for w in normal['windows']], name)

    def test_the_scene_envelope_contract_refreshes_glazing_and_summary(self):
        for name in FIXTURES:
            low = copy.deepcopy(FIXTURES[name])
            low['windows'] = []
            low['wall_height_m'] = 1.35
            gen.add_exterior_windows(low)
            final = gen.apply_scene_envelope_contract_v16_21p(low)
            self.assertEqual(final['wall_height_m'], 3.0)
            for w in final['windows']:
                self.assertAlmostEqual(w['glazing']['pane_area_m2'], wr.glazing(w, 3.0)['pane_area_m2'], places=3)
            for rid, s in final['window_rules']['rooms'].items():
                if s['window_count'] and wr.ROOM_RULES.get(s['kind'], {}).get('daylight'):
                    self.assertTrue(s['daylight_ok'], (name, rid, s))

    def test_window_contract_carries_the_glazing(self):
        plan = windows_for('house_b')
        contract = gen.build_window_contract_v14(plan)
        self.assertTrue(all(c.get('glazing') for c in contract))


if __name__ == '__main__':
    unittest.main()
