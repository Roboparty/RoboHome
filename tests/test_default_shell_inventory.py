from pathlib import Path
import json,sys,unittest
from engine.scene_spec import parse_text_scene
from furnishing_adapter import align_to_shell
import task_scene_pipeline as pipeline
class DefaultShellTests(unittest.TestCase):
 def test_default_text_matches_real_bedroom_ids_and_all_shells(self):
  folder=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/configs/floorplans'
  plans=[]
  for name in ('demo_floorplans.json','rplan_production_25.json'):
   if (folder/name).is_file():
    corpus=json.loads((folder/name).read_text())
    plans+=corpus.get('plans') if isinstance(corpus,dict) else corpus
  self.assertTrue(plans)
  for plan in plans:
   raw=pipeline.default_scene_description(plan)
   spec=parse_text_scene(raw,seed=3)
   aligned=align_to_shell(spec,{'floor_plan':plan})
   self.assertTrue(aligned['entities'])
   ids={r['room_id'] for r in aligned['rooms']}
   self.assertTrue(all(e['room_id'] in ids for e in aligned['entities']))
   expected=len([r for r in plan['rooms'] if 'bedroom' in r['room_type']])
   self.assertEqual(len([r for r in aligned['rooms'] if r['room_type']=='bedroom']),expected)
if __name__=='__main__':unittest.main()
