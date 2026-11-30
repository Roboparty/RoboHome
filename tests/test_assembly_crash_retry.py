import copy
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0,str((Path(__file__).resolve().parents[1] / 'src')/'engine/source/scripts/internal/scene_generation/real_assets'))
import stable_pipeline as sp


class AssemblyCrashRetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.scene=self.root/'fullhome_asset_v16_000';self.scene.mkdir()
        (self.scene/'input.json').write_text('{"input":1}')
        self.config={'out_root':str(self.root),'stage_timeout_s':10}
        self.argv=[sys.executable,'-c','pass']
        self.inputs={'input':sp.HashMemo().digest(self.scene/'input.json')}

    def run_stage(self):
        return sp.run_assembly_with_crash_retry('assemble',self.argv,self.scene,self.config,dict(os.environ),self.inputs)

    def record(self,code,timeout=None):
        log=self.scene/'logs/assemble.log';log.parent.mkdir(exist_ok=True);log.write_text('exit='+str(code))
        return dict(name='assemble',exit_code=code,passed=code==0 and timeout is None,timeout_reason=timeout,
                    log=str(log),elapsed_s=.01,process_id=999999999,process_group_quiescent=True)

    def receipts(self):
        return list((self.root/'_assembly_attempts').glob('*/*/receipt.json'))

    def test_sigsegv_then_success_restores_inputs_and_preserves_failed_products(self):
        calls=[]
        def command(name,argv,scene,config,env):
            calls.append((config['stage_timeout_s'],env['TMPDIR']))
            if len(calls)==1:
                (scene/'input.json').write_text('{"dirty":true}')
                (scene/'partial.blend').write_text('half saved')
                (Path(env['TMPDIR'])/'scene.crash.txt').write_text('first native stack')
                return self.record(-11)
            self.assertEqual((scene/'input.json').read_text(),'{"input":1}')
            self.assertFalse((scene/'partial.blend').exists())
            (scene/'final.blend').write_text('new')
            return self.record(0)
        with patch.object(sp,'run_command',side_effect=command):
            result=self.run_stage()
        self.assertTrue(result['passed']);self.assertEqual(len(calls),2)
        self.assertLess(calls[1][0],calls[0][0]);self.assertNotEqual(calls[0][1],calls[1][1])
        receipt=sp.read_json(Path(result['assembly_retry_receipt']))
        failed=Path(receipt['attempts'][0]['archived_scene'])
        self.assertEqual((failed/'partial.blend').read_text(),'half saved')
        self.assertEqual((failed/'input.json').read_text(),'{"dirty":true}')
        self.assertEqual(Path(receipt['attempts'][0]['log']).read_text(),'exit=-11')
        self.assertEqual((Path(calls[0][1])/'scene.crash.txt').read_text(),'first native stack')
        before=Path(receipt['before_assemble'])/'input.json'
        self.assertNotEqual(before.stat().st_ino,(self.scene/'input.json').stat().st_ino)
        self.assertEqual(receipt['shared_budget_s'],10)
        self.assertLess(receipt['elapsed_s'],10)

    def test_second_sigsegv_stops_after_one_extra_process(self):
        with patch.object(sp,'run_command',side_effect=lambda *args:self.record(-11)) as run:
            result=self.run_stage()
        self.assertFalse(result['passed']);self.assertEqual(run.call_count,2)
        self.assertEqual(len(sp.read_json(Path(result['assembly_retry_receipt']))['attempts']),2)

    def test_normal_error_timeout_and_cancel_do_not_retry(self):
        for code,timeout in [(1,None),(-15,None),(-9,None),(-11,'subprocess_stage_timeout')]:
            with self.subTest(code=code,timeout=timeout):
                with patch.object(sp,'run_command',side_effect=lambda *args:self.record(code,timeout)) as run:
                    result=self.run_stage()
                self.assertFalse(result['passed']);self.assertEqual(run.call_count,1)

    def test_explicit_geometry_failure_even_with_sigsegv_is_not_retried(self):
        def command(*args):
            (self.scene/'real_asset_import_audit.json').write_text('{"passed":false,"error":"geometry mismatch"}')
            return self.record(-11)
        with patch.object(sp,'run_command',side_effect=command) as run:
            result=self.run_stage()
        self.assertEqual(run.call_count,1)
        self.assertEqual(sp.read_json(Path(result['assembly_retry_receipt']))['status'],'explicit_assembly_failure_not_retried')

    def test_failed_import_progress_is_not_retried(self):
        def command(*args):
            (self.scene/'import_progress.json').write_text('{"result":"failed"}')
            return self.record(-11)
        with patch.object(sp,'run_command',side_effect=command) as run:
            result=self.run_stage()
        self.assertEqual(run.call_count,1);self.assertFalse(result['passed'])

    def test_remaining_group_blocks_archiving_and_retry(self):
        with patch.object(sp,'run_command',side_effect=lambda *args:self.record(-11)) as run, patch.object(sp,'_process_group_absent',return_value=False):
            result=self.run_stage()
        self.assertEqual(run.call_count,1);self.assertFalse(result['passed'])
        self.assertEqual((self.scene/'input.json').read_text(),'{"input":1}')
        self.assertFalse(any((self.root/'_assembly_attempts').rglob('failed_attempt_01')))

    def test_external_interruption_is_recorded_and_propagates(self):
        with patch.object(sp,'run_command',side_effect=KeyboardInterrupt) as run:
            with self.assertRaises(KeyboardInterrupt):self.run_stage()
        self.assertEqual(run.call_count,1)
        self.assertEqual(sp.read_json(self.receipts()[0])['status'],'cancelled')

    def test_concurrent_source_change_after_copy_blocks_first_process(self):
        original=sp.shutil.copytree
        def copytree(source,destination,*args,**kwargs):
            result=original(source,destination,*args,**kwargs)
            (Path(source)/'input.json').write_text('changed after copy')
            return result
        with patch.object(sp.shutil,'copytree',side_effect=copytree),patch.object(sp,'run_command') as run:
            with self.assertRaisesRegex(ValueError,'snapshot_changed'):self.run_stage()
        self.assertEqual(run.call_count,0)
        self.assertEqual(sp.read_json(self.receipts()[0])['status'],'retry_setup_failed')

    def test_first_success_retains_existing_checkpoint_reuse_semantics(self):
        import ast
        tree=ast.parse(Path(sp.__file__).read_text())
        node=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='run_stage')
        store=sp.StageStore(self.root/'checkpoints.json',resume=True)
        scope=dict(vars(sp),config=self.config,env=dict(os.environ),store=store)
        exec(compile(ast.Module(body=[node],type_ignores=[]),sp.__file__,'exec'),scope)
        output=self.scene/'success.blend'
        def command(*args):
            output.write_text('complete')
            return self.record(0)
        with patch.object(sp,'run_command',side_effect=command) as run:
            first=scope['run_stage']('assemble',self.argv,self.scene,self.inputs,[output])
            second=scope['run_stage']('assemble',self.argv,self.scene,self.inputs,[output])
        self.assertTrue(first['passed']);self.assertTrue(second['passed'])
        self.assertEqual(second['status'],'reused');self.assertEqual(run.call_count,1)
        self.assertEqual(len(self.receipts()),1)
        self.assertEqual(len(sp.read_json(self.receipts()[0])['attempts']),1)

    def test_copy_failure_is_explicit_and_never_runs_command(self):
        with patch.object(sp.shutil,'copytree',side_effect=OSError('copy failed')),patch.object(sp,'run_command') as run:
            with self.assertRaisesRegex(OSError,'copy failed'):self.run_stage()
        self.assertEqual(run.call_count,0)
        self.assertEqual(sp.read_json(self.receipts()[0])['status'],'retry_setup_failed')

    def test_restore_failure_keeps_original_crash_scene(self):
        original=sp.shutil.copytree;calls=[]
        def copytree(*args,**kwargs):
            calls.append(args)
            if len(calls)==2:raise OSError('restore failed')
            return original(*args,**kwargs)
        with patch.object(sp.shutil,'copytree',side_effect=copytree),patch.object(sp,'run_command',side_effect=lambda *args:self.record(-11)) as run:
            with self.assertRaisesRegex(OSError,'restore failed'):self.run_stage()
        self.assertEqual(run.call_count,1)
        receipt=sp.read_json(self.receipts()[0])
        self.assertTrue((Path(receipt['attempts'][0]['archived_scene'])/'input.json').is_file())
        self.assertEqual(receipt['status'],'retry_setup_failed')

    def test_shared_deadline_exhaustion_does_not_restart(self):
        self.config['stage_timeout_s']=.04
        def command(*args):
            time.sleep(.06)
            return self.record(-11)
        with patch.object(sp,'run_command',side_effect=command) as run:result=self.run_stage()
        self.assertEqual(run.call_count,1);self.assertFalse(result['passed'])
        self.assertEqual(result['timeout_reason'],'shared_assembly_budget_exhausted')

    def test_foreign_scene_and_symlink_are_rejected(self):
        self.config['out_root']=str(self.root/'other')
        with self.assertRaisesRegex(ValueError,'outside_output_root'):self.run_stage()
        self.config['out_root']=str(self.root)
        (self.scene/'external').symlink_to(self.root/'missing')
        with self.assertRaisesRegex(ValueError,'symlink'):self.run_stage()

    def test_archive_symlink_escape_is_rejected(self):
        other=self.root/'elsewhere';other.mkdir()
        (self.root/'_assembly_attempts').symlink_to(other,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'archive_outside_output_root'):self.run_stage()

    def test_real_timeout_child_is_terminated_and_not_retried(self):
        self.config['stage_timeout_s']=.1
        self.argv=[sys.executable,'-B','-c','import time; time.sleep(20)']
        result=self.run_stage()
        self.assertFalse(result['passed'])
        receipt=sp.read_json(Path(result['assembly_retry_receipt']))
        self.assertEqual(len(receipt['attempts']),1)
        self.assertEqual(receipt['attempts'][0]['exit_code'],-signal.SIGTERM)
        self.assertTrue(sp._process_group_absent(receipt['attempts'][0]['process_id']))

    def test_missing_outputs_are_still_rejected_after_command_success(self):
        import ast
        tree=ast.parse(Path(sp.__file__).read_text())
        node=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='run_stage')
        scope=dict(vars(sp),config=self.config,env=dict(os.environ),
                   store=sp.StageStore(self.root/'checkpoints.json'))
        exec(compile(ast.Module(body=[node],type_ignores=[]),sp.__file__,'exec'),scope)
        with patch.object(sp,'run_command',side_effect=lambda *args:self.record(0)):
            result=scope['run_stage']('assemble',self.argv,self.scene,self.inputs,[self.scene/'missing.blend'])
        self.assertFalse(result['passed'])
        self.assertFalse((self.root/'checkpoints.json').exists())

    def test_real_sigsegv_child_then_success_uses_new_process_and_same_inputs(self):
        # A tiny real child exercises negative POSIX return codes and group
        # quiescence without Blender, assets, layout, render or core files.
        script=self.root/'child.py';marker=self.root/'once'
        script.write_text("""import json,os,resource,signal,sys
from pathlib import Path
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
scene,marker=map(Path,sys.argv[1:])
if not marker.exists():
 marker.write_text(str(os.getpid()))
 (scene/'input.json').write_text('dirty')
 os.kill(os.getpid(),signal.SIGSEGV)
assert (scene/'input.json').read_text()=='{"input":1}'
(scene/'child.json').write_text(json.dumps({'pid':os.getpid(),'previous_pid':int(marker.read_text())}))
""")
        self.argv=[sys.executable,'-B',str(script),str(self.scene),str(marker)]
        # Execute the actual production run_stage body, including the new
        # assembly dispatch and the existing durable-output checkpoint gate.
        import ast
        tree=ast.parse(Path(sp.__file__).read_text())
        node=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='run_stage')
        scope=dict(vars(sp),config=self.config,env=dict(os.environ),
                   store=sp.StageStore(self.root/'checkpoints.json'))
        exec(compile(ast.Module(body=[node],type_ignores=[]),sp.__file__,'exec'),scope)
        result=scope['run_stage']('assemble',self.argv,self.scene,self.inputs,[self.scene/'child.json'])
        self.assertTrue(result['passed'])
        self.assertIn('assemble',sp.read_json(self.root/'checkpoints.json'))
        child=sp.read_json(self.scene/'child.json');self.assertNotEqual(child['pid'],child['previous_pid'])
        receipt=sp.read_json(Path(result['assembly_retry_receipt']))
        self.assertEqual([r['exit_code'] for r in receipt['attempts']],[-11,0])
        self.assertTrue(receipt['attempts'][0]['process_group_quiescent'])


if __name__=='__main__':
    unittest.main()
