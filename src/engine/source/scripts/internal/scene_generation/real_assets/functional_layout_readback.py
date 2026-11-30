"""Check functional relationships against independently read saved-mesh bounds."""
import hashlib
import json


def audit(scene,composition,records):
    path=scene/'functional_layout_requirements.json'
    if not path.exists():return None
    request=json.loads(path.read_text())
    if request.get('schema')!='rhg.functional_layout_requirements.v1':raise ValueError('Invalid functional requirements')
    poses={}
    for e in composition['entities']:
        r=records[e['entity_id']];binding=request['entities'][e['entity_id']]
        if any(e.get(k)!=binding[k] for k in ('asset_id','asset_sha256','runtime_sha256')):
            raise ValueError('Functional source identity differs from saved scene')
        poses[e['entity_id']]=dict(e,center_xy_m=[(r['low'][i]+r['high'][i])/2 for i in (0,1)],
            base_z_m=r['low'][2],source_functional_layout=binding['functional_layout'],
            seating_back_wall=binding.get('seating_back_wall'))
    if len(poses)!=request['entity_denominator']:raise ValueError('Functional entity denominator changed')
    from functional_asset_policy import enabled,errors
    from joint_layout import front_vector
    failures=[]
    if enabled({'functional_layout_policy':request['policy']}):
        for eid,pose in poses.items():
            failures.extend(dict(entity_id=eid,**error) for error in errors(pose,poses,composition['floor_plan'],front_vector))
    result={'schema':'rhg.saved_functional_layout.v1','passed':not failures,'policy':request['policy'],
        'entity_denominator':len(poses),'failures':failures,'criteria':request['criteria'],
        'requirements_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
        'readback':'saved Blender mesh world bounds plus source-bound functional front and attribute evidence',
        'pose_modified':False,'robot_execution':False}
    (scene/'functional_layout_readback.json').write_text(json.dumps(result,indent=2))
    return result
