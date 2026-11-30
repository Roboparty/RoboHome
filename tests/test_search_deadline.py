import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=(Path(__file__).resolve().parents[1] / 'src')
CODE=ROOT/'engine/source/scripts/internal/scene_generation/real_assets'
sys.path[:0]=[str(CODE),str(CODE.parent)]
import joint_layout
from task_scene_setup import native_request

class SearchDeadlineTests(unittest.TestCase):
    def test_whole_solve_budget_not_reset_by_room(self):
        deadline=joint_layout.SearchDeadline({'max_seconds_total':120},100)
        self.assertFalse(deadline.expired(219.999))
        self.assertTrue(deadline.expired(220))
        self.assertTrue(deadline.expired(400))

    def test_omission_preserves_callers_without_total_budget(self):
        self.assertFalse(joint_layout.SearchDeadline({},100).expired(1e20))

    def test_invalid_budgets_fail_closed(self):
        for value in [0,-1,True,'120',float('nan'),float('inf')]:
            with self.subTest(value=value),self.assertRaises(ValueError):
                joint_layout.SearchDeadline({'max_seconds_total':value},0)

    def test_default_request_preserves_node_budget_and_leaves_stage_headroom(self):
        request=native_request(dict(entities=[],task_text='fixture'))
        self.assertEqual(request['search']['max_nodes_per_room'],80000)
        self.assertEqual(request['search']['max_seconds_total'],1800)
        self.assertEqual(request['search']['max_seconds_per_room'],3600)

    def test_preparation_deadline_writes_recoverable_structured_failure(self):
        entity=dict(entity_id='chair',room_id='living',role='chair',dimensions_m=[1,1,1])
        manifest=dict(entities=[entity],floor_plan=dict(rooms=[dict(room_id='living',bounds_m=[0,0,4,4])]))
        request=dict(_sha256='fixture',mode='locked',task_text='fixture',
            search=dict(max_seconds_total=120),support_region_policy='legacy_vertex',
            floor_cover_policy='legacy',furniture=[dict(entity_id='chair',asset_id='asset')])
        clock=iter([0]+[121]*100)
        with tempfile.TemporaryDirectory() as directory,patch.dict('os.environ',{},clear=True),patch.object(joint_layout.time,'monotonic',side_effect=lambda:next(clock)):
            with self.assertRaisesRegex(joint_layout.JointLayoutFailure,'search_budget_exhausted'):
                joint_layout.solve(manifest,[],request,directory)
            report=json.loads((Path(directory)/'joint_search_report.json').read_text())
        self.assertEqual(report['status'],'search_budget_exhausted')
        self.assertFalse(report['passed'])
        self.assertEqual(report['rooms'][0]['budget_reason'],'max_seconds_total')
        self.assertEqual(report['rooms'][0]['budget_phase'],'candidate_preparation')
        self.assertIn('assignment_at_budget',report['rooms'][0])

if __name__=='__main__':unittest.main()
