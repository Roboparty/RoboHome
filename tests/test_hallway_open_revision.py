import json
from pathlib import Path
import pytest
from hallway_open_revision import revise_plan

SOURCE = Path(__file__).resolve().parents[1] / 'tests/fixtures/current_home_floor_plan.json'

def test_full_width_hallway_removes_only_its_door():
 if not SOURCE.is_file():
  pytest.skip('RPLAN-derived fixture is not distributed: ' + SOURCE.name)
 p=json.loads(SOURCE.read_text())
 assert p
 r,receipt=revise_plan(p)
 assert receipt['clear_width_m']==1.46
 assert len(r['doors'])==len(p['doors'])-1
 assert all(d['door_id']!='door__hallway__living' for d in r['doors'])
 assert r['rooms']==p['rooms'] and r['windows']==p['windows']
 assert any(d['door_id']=='door__hallway__living' for d in p['doors'])
