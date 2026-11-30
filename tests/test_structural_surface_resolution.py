import importlib.util
from pathlib import Path
import pytest
P=(Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/structural_surface_resolution.py'
s=importlib.util.spec_from_file_location('ssr',P);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)

def box(name,lo,hi):return dict(name=name,low=lo,high=hi)
def vol(c):return (c['high'][0]-c['low'][0])*(c['high'][1]-c['low'][1])*(c['high'][2]-c['low'][2])
def test_corner_and_lintel_do_not_duplicate_volume_or_external_face():
 boxes=[box('a',[0,0,0],[4,.2,3]),box('b',[0,0,0],[.2,4,3]),box('c',[3.8,0,2.4],[5.2,.2,3])]
 r=m.partition_boxes(boxes)
 assert sum(map(vol,r))==pytest.approx(4*.2*3+.2*4*3-.2*.2*3+1.2*.2*.6)
 for i,a in enumerate(r):
  for b in r[i+1:]:assert not all(min(a['high'][k],b['high'][k])-max(a['low'][k],b['low'][k])>1e-7 for k in range(3))
 assert {c['name'] for c in r}=={'a','b','c'}
def test_adjacent_ceiling_overlap_has_exactly_one_owner_at_seam():
 r=m.partition_boxes([box('dining',[0,0,3],[5,3.1,3.12]),box('living',[0,2.9,3],[5,8,3.12])])
 assert sum(map(vol,r))==pytest.approx(5*8*.12)
 assert sum(c['low'][0]<2<c['high'][0] and c['low'][1]<=3<c['high'][1] for c in r)==1

def test_covered_threshold_is_removed_but_exterior_landing_remains():
 result=m.uncovered_threshold_boxes([box('threshold',[4.8,2,-.036],[5.2,3,0])],[[0,0,5,5]])
 assert sum(map(vol,result))==pytest.approx(.2*1*.036)
 assert min(c['low'][0] for c in result)==5
 assert max(c['high'][2] for c in result)==0

def test_partition_rejects_invalid_or_duplicate_boxes():
 with pytest.raises(ValueError):m.partition_boxes([box('a',[0,0,0],[1,1,0])])
 with pytest.raises(ValueError):m.partition_boxes([box('a',[0,0,0],[1,1,1]),box('a',[0,0,0],[1,1,1])])
