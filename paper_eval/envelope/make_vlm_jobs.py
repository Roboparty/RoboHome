"""Collect, for one finished run, the images and rule findings the VLM audit needs. Usage: make_vlm_jobs.py <run_dir> <out_dir>"""
import json
import shutil
import sys
from pathlib import Path

run, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
conv = json.loads((run / 'layout_conventions.json').read_text())
views = json.loads((run / 'render_views/selectedroomviews.json').read_text())
render_of = {}
for row in views['selected_images']:
    render_of.setdefault(row['room_id'], row['path'])
TYPES = dict(kitchen='kitchen', dining='dining room', bath='bathroom', master='master bedroom', living='living room', guest='guest bedroom',
             balcony='balcony', study='study')
room_types = {rid: TYPES.get(rid.rstrip('0123456789_'), TYPES.get(rid)) for rid in conv['rooms']}
jobs = []
for plan in sorted((run / 'room_plans').glob('*.png')):
    rid = plan.stem
    images = [f'{rid}_plan.png']
    shutil.copy2(plan, out / images[0])
    if rid in render_of and (run / 'render_views' / render_of[rid]).exists():
        images.append(f'{rid}_render.png')
        shutil.copy2(run / 'render_views' / render_of[rid], out / images[1])
    findings = [f"{f.get('severity')} {f.get('rule')}: {f.get('message') or f.get('detail')}" for f in conv.get('findings', [])
                if f.get('room_id') == rid]
    jobs.append(dict(room_id=rid, room_type=room_types.get(rid) or rid, images=images, rule_findings=findings))
(out / 'jobs.json').write_text(json.dumps(jobs, ensure_ascii=False, indent=1))
print(len(jobs), 'rooms;', sum(len(j['images']) == 2 for j in jobs), 'with a render')
