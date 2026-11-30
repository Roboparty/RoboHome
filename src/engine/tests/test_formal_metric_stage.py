"""The formal native dispatcher must execute and gate metric verification."""

from pathlib import Path as _FixturePath

def _fixture_path(value):
    return str((_FixturePath(__file__).parent / 'fixtures' / value).resolve())

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from process_control import execute_command


def adapter():
    spec=importlib.util.spec_from_file_location('formal_metric_adapter',ROOT/'real_test/run_server_house.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


class NativeMetricStageTests(unittest.TestCase):
    def test_formal_commands_place_metric_between_saved_and_geometry(self):
        module=adapter()
        commands=module.native_commands(ROOT/'source',_fixture_path('runtime'),_fixture_path('request'),_fixture_path('output'))
        self.assertEqual(len(commands),4)
        self.assertEqual(commands[0][-2:],['--stop-after','assemble'])
        self.assertEqual([Path(c[c.index('--python')+1]).name for c in commands[1:]],
            ['verify_saved_blend.py','verify_metric_layout.py','verify_scene_geometry.py'])

    def run_dispatch(self,directory,variant):
        module=adapter();root=Path(directory).resolve();source=root/'source';source.mkdir()
        output=root/'execution/generated';scene=output/'fullhome_asset_v16_000';scene.mkdir(parents=True)
        runtime=root/'runtime.json';runtime.write_text(json.dumps(dict(cache_root=str(root/'cache'))))
        track=root/'dispatched.jsonl'
        commands=[]
        for index,name in enumerate((None,'saved_blend_verification.json','metric_layout_verification.json','independent_saved_geometry.json')):
            program='from pathlib import Path; import json; '
            program+=f'p=Path({str(track)!r}); p.open("a").write({str(index)!r}+"\\n"); '
            if name is not None and not (index==2 and variant=='missing_report'):
                value=({'passed':False} if variant=='false_report' else {'passed':1} if variant=='non_bool_report' else {'passed':True}) if index==2 else {'passed':True}
                program+=f'Path({str(scene/name)!r}).write_text({json.dumps(value)!r}); '
            code=75 if index==0 else 1 if index==2 and variant=='nonzero' else 0
            program+=f'raise SystemExit({code})'
            commands.append([sys.executable,'-B','-c',program])
        args=SimpleNamespace(source=source,runtime=runtime,request=root/'request.json',output=output)
        with patch.object(module,'ROOT',root),patch.object(module,'native_commands',return_value=commands),\
             patch.object(module,'seed_material_cache',return_value={'seeded':[]}),patch.dict(os.environ):
            result=module.native(args)
        scope=json.loads((output.parent/'native_scope.json').read_text())
        return module,result,scope,track

    def test_native_success_records_metric_report_and_actual_subprocess_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            module,result,scope,track=self.run_dispatch(directory,'success')
            self.assertEqual(result,0,scope);self.assertTrue(scope['passed'])
            self.assertEqual(track.read_text().splitlines(),['0','1','2','3'])
            self.assertEqual(len(scope['stages']),4)
            metric=scope['stages'][2]
            self.assertEqual(metric['exit_code'],0);self.assertTrue(metric['scope_passed'])
            self.assertEqual(metric['expected_exit_codes'],[0])
            self.assertFalse(metric['timed_out']);self.assertTrue(metric['cleanup_passed'])
            self.assertEqual(Path(metric['verification_path']).name,'metric_layout_verification.json')
            self.assertEqual(metric['verification_sha256'],module.digest(metric['verification_path']))
            self.assertEqual(json.loads((Path(directory)/'execution/native_stage_02.receipt.json').read_text()),metric)

    def test_metric_failure_missing_report_and_nontrue_report_stop_native_geometry(self):
        for variant in ('nonzero','missing_report','false_report','non_bool_report'):
            with self.subTest(variant=variant),tempfile.TemporaryDirectory() as directory:
                _,result,scope,track=self.run_dispatch(directory,variant)
                self.assertEqual(result,1);self.assertFalse(scope['passed'])
                self.assertEqual(track.read_text().splitlines(),['0','1','2'])
                self.assertEqual(len(scope['stages']),3)
                self.assertFalse(scope['stages'][2]['scope_passed'])
                if variant!='nonzero':
                    self.assertEqual(Path(scope['stages'][2]['verification_path']).name,'metric_layout_verification.json')
                self.assertFalse((Path(directory)/'execution/generated/fullhome_asset_v16_000/independent_saved_geometry.json').exists())


@unittest.skipUnless(os.environ.get('RHG_FORMAL_METRIC_CASES'),'Requires real saved furnished copies')
class ActualFormalMetricStageTests(unittest.TestCase):
    def test_actual_saved_copies_execute_formal_metric_command(self):
        module=adapter();base=Path(os.environ['RHG_FORMAL_METRIC_CASES'])
        logs=Path(os.environ['RHG_FORMAL_METRIC_LOGS']);logs.mkdir(parents=True,exist_ok=True)
        for case in ('case02','case03'):
            with self.subTest(case=case):
                scene=base/case
                names=('metric_layout_spec.json','metric_freeze_receipt.json')
                before={name:(scene/name).read_bytes() for name in names}
                argv=module.native_commands(ROOT/'source',_fixture_path('runtime'),_fixture_path('request'),scene.parent)[2]
                argv[argv.index('--scene')+1]=str(scene)
                with patch.dict(os.environ,module.runtime_environment(ROOT,native=True)):
                    receipt=execute_command(argv,Path(_fixture_path('tmp')),logs/(case+'.log'),420)
                self.assertTrue(module.scope_passed(receipt,(0,)),receipt)
                report=scene/'metric_layout_verification.json'
                self.assertIs(json.loads(report.read_text())['passed'],True)
                self.assertEqual(before,{name:(scene/name).read_bytes() for name in names})
                receipt.update(verification_path=str(report),verification_sha256=module.digest(report),
                    scope_passed=True,scope='actual_formal_metric_stage_only_not_whole_native_run')
                module.save(logs/(case+'.receipt.json'),receipt)

    def test_formal_entry_retains_original_gate_without_corrections(self):
        module=adapter();logs=Path(os.environ['RHG_FORMAL_METRIC_LOGS'])
        copies=ROOT/'runs/support_reconciliation_01/inputs'
        rows=json.loads((copies/'copy_receipt.json').read_text())
        original=next(Path(r['source']).parent for r in rows
            if r['copy']==str(copies/'case02/composition_manifest.runtime.json'))
        with tempfile.TemporaryDirectory(dir=logs) as directory:
            scene=Path(directory)
            for name in ('composition_manifest.runtime.json','metric_layout_spec.json',
                         'metric_freeze_receipt.json','saved_blend_verification.json'):
                (scene/name).write_bytes((original/name).read_bytes())
            current=json.loads((scene/'composition_manifest.runtime.json').read_text())
            self.assertFalse(current.get('support_reconciliation'))
            frozen={name:(scene/name).read_bytes() for name in ('metric_layout_spec.json','metric_freeze_receipt.json')}
            argv=module.native_commands(ROOT/'source',_fixture_path('runtime'),_fixture_path('request'),scene.parent)[2]
            argv[argv.index('--scene')+1]=str(scene)
            for variant in ('unchanged','invalid_base'):
                if variant=='invalid_base':
                    current['entities'][0]['base_z_m']+=2e-9
                    (scene/'composition_manifest.runtime.json').write_text(json.dumps(current))
                with patch.dict(os.environ,module.runtime_environment(ROOT,native=True)):
                    receipt=execute_command(argv,Path(_fixture_path('tmp')),logs/('original_'+variant+'.log'),420)
                result=json.loads((scene/'metric_layout_verification.json').read_text())
                if variant=='unchanged':
                    self.assertTrue(module.scope_passed(receipt,(0,)),receipt);self.assertTrue(result['passed'])
                else:
                    self.assertNotEqual(receipt['exit_code'],0);self.assertFalse(result['passed'])
                    self.assertIn('bottom_z:'+current['entities'][0]['entity_id'],result['failures'])
                self.assertEqual(frozen,{name:(scene/name).read_bytes() for name in frozen})
                receipt.update(metric_passed=result['passed'],metric_failures=result['failures'],
                    scope='original_metric_gate_without_derivation')
                module.save(logs/('original_'+variant+'.receipt.json'),receipt)


if __name__=='__main__':
    unittest.main(verbosity=2)
