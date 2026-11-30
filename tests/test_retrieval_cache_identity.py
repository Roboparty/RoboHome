import copy,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import dynamic_selection as d
class IdentitySeparation(unittest.TestCase):
 def test_full_discovery_uses_new_matrix_keeps_sealed_cache_identity(self):
  runtime={'annotation_index':'/sealed/legacy.sqlite3','annotation_sha256':'sealed','retrieval_index':'/new/full.sqlite3'}
  seen=[]
  def retrieve(path,*a,**kw):
   seen.append(path);return {'status':'failed','errors':['stop_after_discovery']}
  with tempfile.TemporaryDirectory() as tmp,patch.object(d,'retrieval_needs',return_value=[]):
   result,_,report=d.prepare_dynamic_domains(runtime,{'entities':[],'furniture':[]},{},Path(tmp),seed=1,retrieve=retrieve,bind=lambda *a:None,load_catalog=lambda *a:None,qualify=lambda *a:None,activate=lambda *a:None)
  self.assertEqual(seen,[Path('/new/full.sqlite3')]);self.assertEqual(result['annotation_index'],runtime['annotation_index']);self.assertEqual(result['annotation_sha256'],'sealed')
if __name__=='__main__':unittest.main()
