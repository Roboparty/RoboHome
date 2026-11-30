import sys,unittest
from pathlib import Path
import yaml
sys.path.insert(0,str((Path(__file__).resolve().parents[1] / 'src')/'engine'))
from scene_spec import parse_text_scene
from task_scene_setup import configure_scene
class NoRobotTests(unittest.TestCase):
 def test_default_furnishing_does_not_require_or_invent_a_robot_task(self):
  spec=parse_text_scene('生成完整住宅场景，包含客厅、餐厅、厨房、卫生间、卧室和阳台。',seed=3)
  self.assertNotIn('robot',spec['constraints'])
  path=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/configs/robots/task_constraints_v1.yaml'
  profile=yaml.safe_load(path.read_text())['robots']['g1']
  result=configure_scene(spec,profile,'test-profile')
  self.assertNotIn('robot',result['constraints'])
  self.assertEqual(result['tasks'],[])
  self.assertTrue(result['entities'])
  self.assertNotIn('experiment_parameters',result['constraints'])
if __name__=='__main__':unittest.main()
