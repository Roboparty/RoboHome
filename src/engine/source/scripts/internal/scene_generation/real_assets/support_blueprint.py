"""Height and support-region sheets from the frozen numeric layout."""
import html
import json


def write(scene,spec):
    rows=[]
    for e in spec['entities']:
        s=e.get('selected_support_surface')
        parent=e['installation']['parent_entity_id'] or 'floor / shell'
        z=s['surface_z_world_m'] if s else (0 if e['installation']['mode']=='floor' else None)
        rows.append((e,parent,z,s))
    h=90+len(rows)*96
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="{h}" viewBox="0 0 1400 {h}">',
           '<rect width="100%" height="100%" fill="#fafafa"/>',
           '<text x="24" y="28" font-size="20">Frozen support / height audit — metres, +Z up</text>',
           '<text x="24" y="53" font-size="13">Source: metric_layout_spec.json | Static geometry only; load, friction and stability unknown</text>']
    for i,(e,parent,z,s) in enumerate(rows):
        y=80+i*96;bottom=e['base_z_m'];top=bottom+e['dimensions_m'][2]
        text=html.escape(e['entity_id'])
        parts.append(f'<text x="24" y="{y+14}" font-size="13">{i+1}. {text}</text>')
        parts.append(f'<text x="24" y="{y+35}" font-size="12">Parent: {html.escape(parent)} | {e["installation"]["mode"]}</text>')
        label='unknown / mounting relation' if z is None else f'{z:.6f}'
        parts.append(f'<text x="24" y="{y+55}" font-size="12">Bottom Z={bottom:.6f}; support Z={label}; top Z={top:.6f}</text>')
        # Same fixed vertical scale for every entity, independent of its height.
        base=y+80;scale=23
        parts.append(f'<rect x="860" y="{base-top*scale}" width="80" height="{e["dimensions_m"][2]*scale}" fill="#8db9b5" stroke="#315c60"/>')
        if z is not None:
            parts.append(f'<path d="M 830 {base-z*scale} H 975" stroke="#d58132" stroke-width="2"/>')
        if s:
            # Parent-local plan view. Even-odd fill leaves the actual holes open.
            allpoints=[p for region in s['polygons'] for p in region['exterior_xy_m']]
            if allpoints:
                lo=[min(p[k] for p in allpoints) for k in (0,1)];hi=[max(p[k] for p in allpoints) for k in (0,1)]
                factor=min(250/max(hi[0]-lo[0],.01),72/max(hi[1]-lo[1],.01))
                def path(poly):
                    return 'M '+' L '.join(f'{1050+(p[0]-lo[0])*factor:.2f},{y+78-(p[1]-lo[1])*factor:.2f}' for p in poly)+' Z'
                for region in s['polygons']:
                    d=' '.join(path(poly) for poly in [region['exterior_xy_m']]+region['holes_xy_m'])
                    parts.append(f'<path d="{d}" fill="#bdd7d4" stroke="#315c60" fill-rule="evenodd" stroke-width=".5"/>')
                parts.append(f'<path d="{path(s["contact_footprint_parent_xy_m"])}" fill="#e2a366" stroke="#923f1d" stroke-width="1"/>')
        parts.append(f'<path d="M 24 {y+90} H 1370" stroke="#ddd"/>')
    parts.append('</svg>')
    (scene/'blueprint_support_heights.svg').write_text('\n'.join(parts))
    (scene/'blueprint_support_table.json').write_text(json.dumps([
        {'entity_id':e['entity_id'],'parent_entity_id':p,'bottom_z_m':e['base_z_m'],
         'support_surface_z_m':z,'installation':e['installation']} for e,p,z,s in rows],indent=2))
