from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


class AssemblyTimingTests(unittest.TestCase):
    def test_shell_baseline_requires_explicit_matching_report_and_blend_marker(self):
        from blender_replace_render import validate_baseline_removal
        report = {'schema':'rhg.layout_shell_blender_report.v1','baseline_mode':'layout_shell_v1',
                  'passed':True,'input_entity_count':0,'imported_count':0,'failed_count':0,
                  'layout_entity_ids':['sofa'],'layout_entity_count':1,'measurements':[]}
        self.assertEqual(validate_baseline_removal(report,[],['sofa'],'layout_shell_v1'),'layout_shell_v1')
        for change,removed,ids,marker in (({'imported_count':1},[],['sofa'],'layout_shell_v1'),
                                         ({},['hidden_furniture'],['sofa'],'layout_shell_v1'),
                                         ({},[],['another_slot'],'layout_shell_v1'),
                                         ({},[],['sofa'],None)):
            with self.assertRaises(ValueError):
                validate_baseline_removal(dict(report,**change),removed,ids,marker)
        self.assertEqual(validate_baseline_removal({'measurements':[{}]},['old_sofa'],['sofa']), 'full_scene')
        with self.assertRaises(ValueError):
            validate_baseline_removal({'measurements':[{}]},[],['sofa'])

    def test_local_save_copies_to_target_temp_and_publishes_complete_bytes(self):
        from assembly_timing import AssemblyTiming, publish_saved_blend
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root/'nas'/'scene.blend'
            target.parent.mkdir()
            target.write_bytes(b'old')
            work = root/'local'
            work.mkdir()
            timer = AssemblyTiming()
            def save(path):
                self.assertEqual(path.parent.parent,work)
                self.assertEqual(target.read_bytes(),b'old')
                path.write_bytes(b'complete packed blend')
            result = publish_saved_blend(target,save,timing=timer,work_root=work)
            self.assertEqual(target.read_bytes(),b'complete packed blend')
            self.assertEqual(result['size_bytes'],len(b'complete packed blend'))
            self.assertEqual(result['target_path'],str(target))
            self.assertEqual(list(work.iterdir()),[])
            self.assertEqual(list(target.parent.iterdir()),[target])
            phases = timer.snapshot()['phase_seconds']
            self.assertTrue({'local_blend_save','delivery_copy','delivery_publish'} <= set(phases))

    def test_copy_or_publish_failure_preserves_prior_target_and_cleans_temporary_files(self):
        import assembly_timing
        for operation in ('copyfileobj','replace'):
            with self.subTest(operation=operation),tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                target = root/'nas'/'scene.blend'
                target.parent.mkdir()
                target.write_bytes(b'prior')
                work = root/'local'
                work.mkdir()
                owner = assembly_timing.shutil if operation == 'copyfileobj' else assembly_timing.os
                with patch.object(owner,operation,side_effect=OSError('publication_failure')):
                    with self.assertRaisesRegex(OSError,'publication_failure'):
                        assembly_timing.publish_saved_blend(target,lambda path:path.write_bytes(b'new'),work_root=work)
                self.assertEqual(target.read_bytes(),b'prior')
                self.assertEqual(list(target.parent.iterdir()),[target])
                self.assertEqual(list(work.iterdir()),[])

    def test_empty_save_is_rejected_before_publication(self):
        from assembly_timing import publish_saved_blend
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/'scene.blend'
            with self.assertRaisesRegex(ValueError,'empty'):
                publish_saved_blend(target,lambda path:path.touch(),work_root=Path(tmp))
            self.assertFalse(target.exists())

    def test_exclusive_phases_and_nested_calls_are_not_double_counted(self):
        from assembly_timing import AssemblyTiming
        now=[0.0]
        timer=AssemblyTiming(clock=lambda:now[0])
        now[0]=1;timer.phase('import')
        def nested():
            now[0]=3
            return 'result'
        self.assertEqual(timer.call('dependency_hash',nested),'result')
        now[0]=4;timer.phase('save')
        now[0]=6
        result=timer.snapshot()
        self.assertEqual(result['phase_seconds'],{'setup':1,'import':3,'save':2})
        self.assertEqual(result['elapsed_s'],6)
        self.assertEqual(sum(result['phase_seconds'].values()),result['elapsed_s'])
        self.assertEqual(result['nested_calls']['dependency_hash'],{'count':1,'elapsed_s':2})


if __name__=='__main__':
    unittest.main()
