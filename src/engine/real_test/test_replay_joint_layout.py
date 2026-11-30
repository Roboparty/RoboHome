import importlib.util
from pathlib import Path
import tempfile
import unittest


class ReplayOutputTests(unittest.TestCase):
    def test_refuses_any_output_overlapping_frozen_case(self):
        path = Path(__file__).with_name('replay_joint_layout.py')
        spec = importlib.util.spec_from_file_location('replay_helper', path)
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            case = root / 'frozen' / 'case_01'
            case.mkdir(parents=True)
            sentinel = case / 'sentinel'
            sentinel.write_bytes(b'immutable')
            for output in (case, case / 'replay', case.parent):
                with self.subTest(output=output):
                    with self.assertRaises(ValueError):
                        helper.prepare_output(case, output)
            self.assertEqual(sentinel.read_bytes(), b'immutable')
            self.assertEqual(list(case.iterdir()), [sentinel])
            output = root / 'new_replay'
            self.assertEqual(helper.prepare_output(case, output), output)
            report = output / 'sentinel'
            report.write_bytes(b'prior evidence')
            with self.assertRaises(FileExistsError):
                helper.prepare_output(case, output)
            self.assertEqual(report.read_bytes(), b'prior evidence')


if __name__ == '__main__':
    unittest.main()
