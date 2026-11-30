"""Path relocation uses platform roots and keeps inputs and JSON intact."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import relocate_paths as rp


def absolute(*parts):
    return str(Path(os.sep, *parts))


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


class Rewrite(unittest.TestCase):
    def test_prefix_is_replaced_on_component_boundaries_only(self):
        old, new, neighbor = absolute('data', 'a'), absolute('new'), absolute('data', 'ab')
        pairs = rp.parse_maps([old + '=' + new])
        text, n = rp.rewrite(f'"{old}/x.json" "{neighbor}/x.json" {old}', pairs)
        self.assertEqual(text, f'"{new}/x.json" "{neighbor}/x.json" {new}')
        self.assertEqual(n, 2)

    def test_the_longest_map_wins(self):
        old, short, long = absolute('data', 'a'), absolute('short'), absolute('long')
        pairs = rp.parse_maps([f'{old}={short}', f'{old}/b={long}'])
        text, _ = rp.rewrite(f'{old}/b/f {old}/c/f', pairs)
        self.assertEqual(text, f'{long}/f {short}/c/f')

    def test_bad_maps_are_refused(self):
        old = absolute('data', 'a')
        for bad in ('data/a=target', old, old + '='):
            with self.assertRaises(SystemExit):
                rp.parse_maps([bad])


class Tool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.src = self.root / 'src'
        self.old, self.new = absolute('mnt', 'fixture', 'data'), str(self.root / 'data')
        self.other, self.other_new = absolute('home', 'fixture'), str(self.root / 'other')
        write(self.src / 'sub' / 'a.json', json.dumps({'p': self.old + '/x.mat', 'q': [self.old + '/y']}))
        write(self.src / 'b.md', f'see {self.old}/x.mat and {self.other}/z\n')
        write(self.src / 'skip.bin', self.old + '/never')
        self.mapping = self.old + '=' + self.new

    def run_tool(self, *args):
        return rp.main(list(args))

    def test_copies_are_written_and_the_input_is_untouched(self):
        before = (self.src / 'sub' / 'a.json').read_text()
        out = self.root / 'out'
        self.assertEqual(self.run_tool('--map', self.mapping, '--out', str(out), str(self.src)), 0)
        self.assertEqual(json.loads((out / 'sub' / 'a.json').read_text()),
                         {'p': self.new + '/x.mat', 'q': [self.new + '/y']})
        self.assertIn(self.new + '/x.mat', (out / 'b.md').read_text())
        self.assertEqual((self.src / 'sub' / 'a.json').read_text(), before)
        self.assertFalse((out / 'skip.bin').exists(), 'only text files are handled')

    def test_in_place_is_refused(self):
        with self.assertRaises(SystemExit):
            self.run_tool('--map', self.mapping, '--out', str(self.src), str(self.src / 'b.md'))

    def test_check_reports_machine_paths_no_map_covers(self):
        self.assertEqual(self.run_tool('--map', self.mapping, '--check', str(self.src)), 1)
        self.assertEqual(self.run_tool('--map', self.mapping, '--map', self.other + '=' + self.other_new,
                                       '--check', str(self.src)), 0)

    def test_json_that_would_break_is_refused(self):
        write(self.src / 'c.json', json.dumps({'p': self.old + '/x'}))
        with self.assertRaises(SystemExit):
            self.run_tool('--map', self.old + '=' + str(self.root / 'quote"'),
                          '--out', str(self.root / 'o2'), str(self.src / 'c.json'))


if __name__ == '__main__':
    unittest.main()
