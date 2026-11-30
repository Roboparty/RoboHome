from residential_quality import evaluate, loss

def test_penalty():
    assert loss(.4,[.25,.6],[0,1.2]) == 0
    assert loss(1.2,[.25,.6],[0,1.2]) == 1

def test_unknown():
    r=evaluate({'entities':[],'floor_plan':{'rooms':[]}}, {})
    assert r['function_completion']['score'] is None
    assert r['soft_layout_score'] is None

def fixture(entities):
    return {'entities':entities,'floor_plan':{'wall_thickness_m':0,'rooms':[{'room_id':'master','room_type':'bedroom','bounds_m':[0,0,4,4]}]}}

def entity(i,**kw):
    return dict(entity_id=i,room_id='master',role='bed',dimensions_m=[2,2,1],center_xy_m=[2,2],**kw)

def test_union_rotation_and_empty():
    r=evaluate(fixture([entity('a',yaw_deg=45),entity('b',yaw_deg=45)]),{})
    assert abs(r['per_room'][0]['measurements'][0]['value']-.25)<1e-9
    assert evaluate(fixture([]),{})['per_room'][0]['measurements'][0]['value']==0

def test_invalid_geometry_unknown():
    a=entity('a');a['center_xy_m']=[float('nan'),0]
    assert evaluate(fixture([a]),{})['per_room'][0]['measurements'][0]['status']=='unknown'

def test_inventory_alias_duplicates_and_gaps():
    spec={'constraints':{'furnishing':{'quantity_program':{'requirements':[{'room_id':'bedroom_1','function':'sleeping','target_count':2,'entity_ids':['a','missing']},{'room_id':'bedroom_1','function':'other','target_count':1,'entity_ids':['a']}],'coverage_gaps':[{'missing_count':1}]}}}}
    r=evaluate(fixture([entity('a'),entity('a')]),spec)['function_completion']
    assert r['fulfilled_count']==1 and r['desired_count']==4
    assert r['score']==25 and not r['all_quantities_fulfilled']
    assert r['duplicate_actual_ids']==['a']

def test_mismatch_and_not_applicable():
    spec={'constraints':{'furnishing':{'quantity_program':{'requirements':[{'room_id':'bedroom_2','function':'sleeping','target_count':1,'entity_ids':['a']}]}}}}
    r=evaluate(fixture([entity('a')]),spec)
    assert r['function_completion']['score']==0
    assert r['per_room'][0]['measurements'][1]['status']=='not_applicable'


import pytest
import subprocess
import os
import sys
from pathlib import Path

def item(i, role, x, y=2, **kw):
    return dict(entity_id=i,room_id='master',role=role,dimensions_m=[1,1,1],center_xy_m=[x,y],**kw)

def metrics(es, name):
    return [m for m in evaluate(fixture(es),{})['per_room'][0]['measurements'] if m['metric']==name]

@pytest.mark.parametrize('front', [[1],['bad',0],[float('nan'),0]])
def test_malformed_front(front):
    assert metrics([item('s','sofa',1,world_front_vector_xy=front),item('t','television',3)],'sofa_tv_angle')[0]['status']=='unknown'

@pytest.mark.parametrize('gap,expected',[(.4,0),(1.2,1)])
def test_coffee_known_gap(gap,expected):
    m=metrics([item('s','sofa',0),item('c','coffee_table',1+gap)],'sofa_coffee_gap')[0]
    assert m['value']==pytest.approx(gap)
    assert m['loss']==pytest.approx(expected)

@pytest.mark.parametrize('front,angle', [([1,0],0),([0,1],90)])
def test_tv_known_angle(front,angle):
    m=metrics([item('s','sofa',1,world_front_vector_xy=front),item('t','television',3)],'sofa_tv_angle')[0]
    assert m['value']==pytest.approx(angle)
    assert m['loss']==(0 if angle==0 else 1)

def test_every_nightstand_and_explicit_bed():
    es=[item('b','bed',0),item('good','nightstand',1.1),item('bad','nightstand',3)]
    rows=metrics(es,'bed_nightstand_gap')
    assert len(rows)==2 and rows[0]['loss']==0 and rows[1]['loss']==1
    es.append(item('near','bed',3))
    es[2]['front_target_entity_id']='b'
    assert metrics(es,'bed_nightstand_gap')[1]['entity_ids']==['b','bad']

def test_duplicate_sofa_evidence():
    s=item('s','sofa',1,world_front_vector_xy=[1,0]); t=item('t','television',3)
    base=evaluate(fixture([s,t]),{})
    duplicate=evaluate(fixture([s,t,dict(s)]),{})
    assert duplicate['soft_layout_score']==base['soft_layout_score']
    assert len(metrics([s,t,dict(s)],'sofa_tv_angle'))==1
    assert metrics([s,t,dict(s,center_xy_m=[0,0])],'sofa_tv_angle')[0]['status']=='unknown'

def test_supported_occupancy():
    m=evaluate(fixture([item('a','decoration',2,supported_by_entity_id='table')]),{})
    assert m['per_room'][0]['measurements'][0]['value']==0

@pytest.mark.parametrize('source',['manifest','spec','shell'])
@pytest.mark.parametrize('alias',['same','symlink','hardlink'])
def test_cli_input_collision(tmp_path,source,alias):
    paths={k:tmp_path/(k+'.json') for k in ('manifest','spec','shell')}
    for p in paths.values():p.write_text('{}')
    out=paths[source] if alias=='same' else tmp_path/'out.json'
    if alias=='symlink':out.symlink_to(paths[source])
    if alias=='hardlink':os.link(paths[source],out)
    result=subprocess.run([sys.executable,str(((Path(__file__).resolve().parents[1] / 'src')/'residential_quality.py')),*[arg for k,p in paths.items() for arg in ('--'+k,str(p))],'--out',str(out)],capture_output=True,text=True)
    assert result.returncode!=0 and '--out must differ' in result.stderr
    assert all(p.read_bytes()==b'{}' for p in paths.values())
