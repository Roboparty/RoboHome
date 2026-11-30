"""The normal seeded policy reaches joint selection without alphabetical pins."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from eligible_candidate_request import compile_request


class SceneSamplingTests(unittest.TestCase):
    def compile(self, override=None):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'source';source.mkdir();scene=root/'scene';scene.mkdir()
            entities=[{'entity_id':role,'role':role,'room_id':'room'} for role in ('bed','plant')]
            (source/'composition_manifest.runtime.json').write_text(json.dumps({'entities':entities}))
            request={'schema':'rhg.scene_request.v1','mode':'pool','task_text':'Furnish this scene.',
                'furniture':[{'entity_id':e['entity_id'],'candidate_asset_ids':[e['role']+'-A',e['role']+'-B']} for e in entities]}
            if override is not None:request['asset_diversity']=override
            path=root/'request.json';path.write_text(json.dumps(request))
            def domain(entity,*args,**kwargs):
                role=entity['role']
                return [(role+'-record-'+suffix,{'asset_id':role+'-'+suffix}) for suffix in ('A','B')],[]
            config={'joint_request':str(path),'asset_selection_policy':'content_diverse_v1','seed':73521}
            with patch('task_asset_selection.prepared_catalog',return_value=({},[])),\
                 patch('layout_surface_feedback.load',return_value={}),\
                 patch('eligible_candidate_request.select_domain',side_effect=domain):
                result=compile_request(config,source,scene)
            return json.loads(result.read_text())

    def test_ordinary_new_scene_uses_scene_seed_for_every_role(self):
        request=self.compile()
        self.assertEqual(request['asset_diversity']['roles'],['bed','plant'])
        self.assertEqual(request['asset_diversity']['seed'],73521)
        self.assertTrue(all(not r['preferred_candidate_record_ids'] for r in request['furniture']))

    def test_frozen_control_can_preserve_original_order(self):
        request=self.compile({'roles':[]})
        self.assertEqual(request['asset_diversity']['roles'],[])
        self.assertTrue(all(len(r['preferred_candidate_record_ids'])==2 for r in request['furniture']))


if __name__=='__main__':unittest.main()
