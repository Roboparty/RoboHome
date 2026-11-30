"""The layout plans are drawn for every room, mark failing entities, and are produced by the audit command line."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import layout_conventions_audit as audit
import room_plan_render
from test_room_audit_rules import BED, SOFA, TABLE, ent, scene


def red_ring_pixels(path):
    image = Image.open(path).convert('RGB')
    return sum(1 for px in image.getdata() if px[0] > 200 and px[1] < 60 and px[2] < 60)


class Plans(unittest.TestCase):
    def test_one_png_per_room_with_the_expected_size(self):
        manifest = scene(BED, SOFA, TABLE)
        with tempfile.TemporaryDirectory() as tmp:
            paths = room_plan_render.render_room_plans(manifest, tmp)
            self.assertEqual(set(paths), {r['room_id'] for r in manifest['floor_plan']['rooms']})
            for rid, path in paths.items():
                self.assertTrue(Path(path).is_file())
                x0, y0, x1, y1 = next(r for r in manifest['floor_plan']['rooms'] if r['room_id'] == rid)['bounds_m']
                width, height = Image.open(path).size
                self.assertEqual(width, int((x1 - x0 + 2 * room_plan_render.MARGIN_M) * room_plan_render.PX_PER_M))
                self.assertGreaterEqual(height, int((y1 - y0 + 2 * room_plan_render.MARGIN_M) * room_plan_render.PX_PER_M))

    def test_a_failing_entity_is_ringed_in_red_and_a_clean_room_is_not(self):
        table = ent('bt', 'dining_table', 'bal', (11.3, 1.5), (2.0, 1.0))
        manifest = scene(BED, table)
        report = audit.audit(manifest)
        with tempfile.TemporaryDirectory() as tmp:
            only_table = [f for f in report['findings'] if f.get('entity_id') == 'bt']
            self.assertTrue(only_table)
            with_findings = room_plan_render.render_room_plans(manifest, tmp, findings=only_table)
            without = room_plan_render.render_room_plans(manifest, tmp + '/plain')
            self.assertGreater(red_ring_pixels(with_findings['bal']), red_ring_pixels(without['bal']))
            self.assertEqual(red_ring_pixels(with_findings['bed']), red_ring_pixels(without['bed']))

    def test_the_audit_command_line_writes_the_plans(self):
        manifest = scene(BED, SOFA, TABLE)
        src = Path(audit.__file__).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            m = Path(tmp) / 'manifest.json'
            m.write_text(json.dumps(manifest))
            out = Path(tmp) / 'audit.json'
            subprocess.run([sys.executable, str(src), '--manifest', str(m), '--out', str(out), '--plans-dir', str(Path(tmp) / 'plans')],
                           stdout=subprocess.DEVNULL, cwd=str(src.parent))
            report = json.loads(out.read_text())
            self.assertEqual(set(report['plans']), {'bed', 'liv', 'bath', 'bal', 'din'})
            self.assertTrue(all(Path(p).is_file() for p in report['plans'].values()))


if __name__ == '__main__':
    unittest.main()
