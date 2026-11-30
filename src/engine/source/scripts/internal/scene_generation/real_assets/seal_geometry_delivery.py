"""Seal a complete static-geometry delivery only after independent readback passes."""
import argparse
import hashlib
import html
import json
from pathlib import Path
from stage_checkpoint import fingerprint,atomic_json
from source_support import transform_polygon,rectangle


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(4*1024*1024),b''):h.update(block)
    return h.hexdigest()


def seal(scene,baseline):
    def read(name):return json.loads((scene/name).read_text())
    spec=read('metric_layout_spec.json');request=read('original_scene_request.json')
    saved=read('saved_blend_verification.json');independent=read('independent_saved_geometry.json')
    metric=read('metric_layout_verification.json');render=read('render_audit.json')
    table=read('blueprint_support_table.json');original=json.loads((baseline/'metric_layout_spec.json').read_text())
    original_request=json.loads((baseline/'original_scene_request.json').read_text())
    assert all(v['passed'] for v in (saved,independent,metric,render))
    assert request['task_text']==original_request['task_text']
    assert request['furniture']==original_request['furniture']
    assert spec['floor_plan']==original['floor_plan']
    assert len(spec['entities'])==len(original['entities'])==52
    assert {e['entity_id'] for e in spec['entities']}=={e['entity_id'] for e in original['entities']}
    assert independent['pair_denominator']==1326 and len(independent['support_readbacks'])==52
    assert len(independent['shell_collision_readbacks'])==52
    indexed={e['entity_id']:e for e in spec['entities']};requirements={e['entity_id']:e for e in request['furniture']}
    for e in spec['entities']:
        assert e['uniform_scale']==1
        req=requirements[e['entity_id']]
        assert e['asset_id'] in (req.get('candidate_asset_ids') or [req['asset_id']])
        assert len(e['asset_sha256'])==64 and len(e['runtime_sha256'])==64
    for e in original['entities']:
        parent=e.get('supported_by_entity_id') or e.get('support_entity_id')
        if parent:assert (indexed[e['entity_id']].get('supported_by_entity_id') or indexed[e['entity_id']].get('support_entity_id'))==parent
    assert len(table)==52
    for row in table:
        e=indexed[row['entity_id']]
        assert row['bottom_z_m']==e['base_z_m']
        if e.get('selected_support_surface'):assert row['support_surface_z_m']==e['selected_support_surface']['surface_z_world_m']
    shell=read('shell_geometry_input.json')
    rooms=spec['floor_plan']['rooms'];scale=70;pad=48
    xmin=min(r['bounds_m'][0] for r in rooms);ymin=min(r['bounds_m'][1] for r in rooms)
    xmax=max(r['bounds_m'][2] for r in rooms);ymax=max(r['bounds_m'][3] for r in rooms)
    width=(xmax-xmin)*scale+2*pad;height=(ymax-ymin)*scale+2*pad
    def xy(p):return ((p[0]-xmin)*scale+pad,height-pad-(p[1]-ymin)*scale)
    def polygon(points,style):
        coords=' '.join(f'{x:.3f},{y:.3f}' for x,y in map(xy,points))
        return f'<polygon points="{coords}" {style}/>'
    def box(b):return [[b[0],b[1]],[b[2],b[1]],[b[2],b[3]],[b[0],b[3]]]
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">',
           '<rect width="100%" height="100%" fill="#fafafa"/>',
           '<text x="20" y="24" font-size="12">Frozen entities + authored door swing zones (red) + access space (green)</text>',
           '<metadata>'+html.escape(json.dumps({'metric_layout_sha256':fingerprint(spec),'shell_input_sha256':digest(scene/'shell_geometry_input.json')}))+'</metadata>']
    for room in rooms:parts.append(polygon(box(room['bounds_m']),'fill="none" stroke="#345" stroke-width="2"'))
    for zone in shell.get('door_swing_keepouts',[]):
        lo,hi=zone['bbox_m'];parts.append(polygon(box([lo[0],lo[1],hi[0],hi[1]]),'fill="#d55" fill-opacity=".25" stroke="#a22" stroke-dasharray="5 3"'))
    for i,e in enumerate(spec['entities']):
        if e.get('operation_space_xy_m'):parts.append(polygon(box(e['operation_space_xy_m']),'fill="#5a6" fill-opacity=".10" stroke="none"'))
        points=transform_polygon(e['source_visual_footprint_polygon_xy_m'],e) if e.get('source_visual_footprint_polygon_xy_m') else rectangle(e)
        color='#ddbe85' if e['role']=='rug' else '#79aaa8'
        parts.append(polygon(points,f'fill="{color}" fill-opacity=".45" stroke="#345" stroke-width=".6"'))
        x,y=xy(e['center_xy_m']);parts.append(f'<text x="{x}" y="{y}" font-size="9" text-anchor="middle"><title>{html.escape(e["entity_id"])}</title>{i+1}</text>')
    parts.append('</svg>');(scene/'blueprint_operating_spaces.svg').write_text('\n'.join(parts))
    constraints={'metric_layout_file_sha256':digest(scene/'metric_layout_spec.json'),
                 'shell_input_sha256':digest(scene/'shell_geometry_input.json'),
                 'door_swing_keepouts':shell.get('door_swing_keepouts',[]),
                 'source_topology_unchanged':True,'pose_source':'metric_layout_spec.json'}
    atomic_json(scene/'layout_constraint_evidence.json',constraints)
    contact_distances=[s['contact_distance_m'] for r in independent['support_readbacks'] for s in r.get('samples',[]) if s.get('contact_distance_m') is not None]
    files=['metric_layout_spec.json','metric_freeze_receipt.json','assembly_numeric_source.json',
           'blueprint.svg','blueprint_support_heights.svg','blueprint_support_table.json',
           'blueprint_operating_spaces.svg','layout_constraint_evidence.json','shell_geometry_input.json',
           'metric_layout_verification.json','saved_blend_verification.json','independent_saved_geometry.json',
           'render_audit.json','original_scene_request.json']
    result={'schema':'rhg.geometry_delivery.v1','passed':True,'scene':str(scene),'entity_count':52,
            'base_plan':'42920','new_base_plan':False,'pair_denominator':1326,
            'maximum_surface_contact_distance_m':max(contact_distances),
            'derived_floor_cover_relations':[e['derived_support_relation']|{'entity_id':e['entity_id']} for e in spec['entities'] if e.get('derived_support_relation')],
            'blend':str(scene/(spec['scene_id']+'.blend')),'blend_sha256':saved['blend_sha256'],
            'native_scale_preserved':True,'task_candidates_and_original_support_relations_preserved':True,
            'geometry_and_materials_verified_after_reopen':True,'blueprint_numbers_match_frozen_spec':True,
            'artifacts':{f:{'path':str(scene/f),'sha256':digest(scene/f),'size_bytes':(scene/f).stat().st_size} for f in files},
            'scope':'static mesh placement, support and surface intersection readback',
            'unknown':['load_capacity','friction','fastener_strength','dynamic_stability','robot_task_success','final_visual_style_quality']}
    atomic_json(scene/'geometry_delivery.json',result)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--scene',required=True,type=Path);p.add_argument('--baseline',required=True,type=Path)
    a=p.parse_args();print(json.dumps(seal(a.scene,a.baseline),indent=2))
