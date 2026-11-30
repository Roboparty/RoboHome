"""Room search keeps running a long failing entity to the end, records per-entity counters and writes progress snapshots.

Background: an early cut-off for an entity with many failed tries was tried and removed, because the
same bath room (seed 1344862746) is solved at node 54413 after 48 backtracks although `shower` had
20001 failed tries before that.
"""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import joint_layout as joint


def run_search(search, pass_attempts=(), poses_b=500):
    """Entities a -> b -> c in one room. b has `poses_b` poses. c never fits.

    b's poses are rejected unless their attempt index is in pass_attempts. When b passes,
    the search recurses into c, which rejects its only pose.
    """
    entities = [dict(entity_id=eid, asset_id='asset-' + eid, role='lamp', room_id='master',
                     dimensions_m=[.2, .2, .2], center_xy_m=[1, 1], yaw_deg=0, base_z_m=0)
                for eid in ('a', 'b', 'c')]
    manifest = dict(entities=entities, floor_plan=dict(rooms=[dict(room_id='master', bounds_m=[0, 0, 5, 5])],
                    wall_height_m=3., wall_thickness_m=.2, doors=[], windows=[]))
    request = dict(mode='pool', _sha256='b' * 64, task_text='Room search observability',
                   furniture=[dict(entity_id=e['entity_id'], candidate_asset_ids=[e['asset_id']]) for e in entities],
                   search=dict(search, max_nodes_per_room=100000, max_seconds_per_room=600),
                   support_region_policy='legacy_vertex', floor_cover_policy='legacy')
    candidates = [dict(asset_id=e['asset_id'], dimensions_m=e['dimensions_m'], category='lamp',
                       canonical_front_axis='+Y') for e in entities]

    def positions(entity, candidate, room, plan, assigned, request, **kwargs):
        count = poses_b if entity['entity_id'] == 'b' else 1
        return [dict(entity, attempt=i) for i in range(count)]

    def errors(pose, assigned, *args):
        eid = pose['entity_id']
        if eid == 'c' or (eid == 'b' and pose['attempt'] not in pass_attempts):
            return [dict(reason='furniture_collision', other='a')]
        return []

    order = {'a': None, 'b': 'a', 'c': 'b'}

    def ready(entity, assigned):
        need = order[entity['entity_id']]
        return need is None or need in assigned

    snapshots = []
    original_save = joint.atomic_json

    def spy(target, data):
        snapshots.append(json.loads(json.dumps(data)))
        return original_save(target, data)

    with tempfile.TemporaryDirectory() as temporary, \
            patch('bind_fixed_layout.prepared_candidate', return_value=True), \
            patch('bind_fixed_layout.semantic_match', return_value=True), \
            patch.object(joint, 'candidate_suitability', return_value=None), \
            patch.object(joint, 'dimension_reason', return_value=None), \
            patch.object(joint, 'support_mode', return_value=None), \
            patch.object(joint, 'positions', side_effect=positions), \
            patch.object(joint, 'placement_errors', side_effect=errors), \
            patch.object(joint, 'atomic_json', side_effect=spy), \
            patch('functional_layout.dependency_ready', side_effect=ready), \
            patch('functional_layout.order_priority', return_value=0):
        with unittest.TestCase().assertRaises(joint.JointLayoutFailure):
            joint.solve(manifest, candidates, request, temporary)
    return snapshots[-1], snapshots


class RoomSearchObservabilityTests(unittest.TestCase):
    def test_entity_with_a_long_failing_run_is_not_cut_off(self):
        # 25000 failed tries for b is more than the 20000 limit of the removed cut-off.
        report, _ = run_search(dict(progress_snapshot_nodes=0), poses_b=25000)
        stats = report['rooms'][0]
        self.assertEqual(report['status'], 'infeasible_on_declared_pose_grid')
        self.assertFalse(stats['budget_exhausted'])
        self.assertNotIn('futile_entity', stats)
        self.assertEqual(stats['nodes'], 1 + 25000)

    def test_per_entity_counters_are_recorded(self):
        report, _ = run_search(dict(progress_snapshot_nodes=0))
        stats = report['rooms'][0]
        self.assertEqual(stats['entity_tries'], {'a': 1, 'b': 500})
        self.assertEqual(stats['entity_entered'], {'a': 1})

    def test_entered_counts_the_poses_that_survived_the_checks(self):
        report, _ = run_search(dict(progress_snapshot_nodes=0), pass_attempts=(0, 7))
        stats = report['rooms'][0]
        self.assertEqual(stats['entity_entered'], {'a': 1, 'b': 2})
        self.assertEqual(stats['entity_tries'], {'a': 1, 'b': 500, 'c': 2})

    def test_progress_snapshots_are_written_while_the_room_is_still_searching(self):
        _, snapshots = run_search(dict(progress_snapshot_nodes=100))
        partial = [s for s in snapshots if s['rooms'] and 'passed' not in s['rooms'][0]]
        self.assertGreaterEqual(len(partial), 4)
        self.assertTrue(all(s['status'] == 'searching' for s in partial))
        self.assertEqual([s['rooms'][0]['nodes'] % 100 for s in partial], [0] * len(partial))
        self.assertTrue(all(s['rooms'][0]['rejections'] for s in partial))
        self.assertTrue(all('b' in s['rooms'][0]['entity_tries'] for s in partial))
        self.assertEqual(snapshots[-1]['status'], 'infeasible_on_declared_pose_grid')


if __name__ == '__main__':
    unittest.main()
