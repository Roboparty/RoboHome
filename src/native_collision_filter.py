"""Run the unchanged native source-solid gate in its configured Python runtime."""
from __future__ import annotations
import json
import copy
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
from engine.source.scripts.internal.scene_generation.real_assets.stage_checkpoint import subprocess_timeout


def _write(path,value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n')


def filter_source_solids(runtime,catalog,record_ids,output_dir,*,timeout_s=None,max_checks=256,session=None,lookup_only=False,resolve_prepared=False):
    if timeout_s is None:
        timeout_s = subprocess_timeout('RHG_COLLISION_FILTER_TIMEOUT_S')
    output=Path(output_dir).resolve();output.mkdir(parents=True,exist_ok=False)
    report=dict(schema='rhg.native_collision_filter.v1',status='failed',records={},errors=[],
        policy='unchanged_native_source_solid_v1',geometry_modified=False)
    try:
        from native_asset_activation import _source_root
        source=_source_root(runtime)
        helpers=source/'scripts/internal/scene_generation/real_assets'
        native_site=source.parent/'inputs/native_site'
        environment=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',
            PYTHONPATH=os.pathsep.join([str(helpers),str(source),str(native_site),str(source.parent)]))
        if runtime.get('blender'):
            environment['RHG_COLLISION_BLENDER'] = runtime['blender']
        refs=sorted(set(record_ids)); cached={}; keys={}; context=None; metadata={}
        if session is not None:
            context=session.collision_context(runtime)
            for ref in refs:
                keys[ref]=session.collision_key(context,catalog[ref])
                value=session.collision_get(keys[ref])
                if value is not None:
                    metadata=value.pop('_session_native_context',{})
                    cached[ref]=dict(value,session_cache_hit=True,current_source_stat_checked=True)
        missing=[ref for ref in refs if ref not in cached]
        payload=dict(candidates={ref:catalog[ref] for ref in missing},
            output=str(output),max_checks=max_checks,source=str(source),
            artifact_cache_root=runtime.get('artifact_cache_root'),lookup_only=lookup_only,
            resolve_prepared=resolve_prepared,runtime=runtime)
        _write(output/'input.json',payload)
        if missing:
            process=subprocess.Popen([runtime['python'],'-B',str(Path(__file__).resolve()),'--worker',str(output/'input.json')],
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=environment,start_new_session=True)
            try:stdout,stderr=process.communicate(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGKILL)
                threading.Thread(target=process.communicate,daemon=True).start()
                report['errors']=['native_collision_source_io_timeout'];_write(output/'result.json',report);return report
            if process.returncode:raise ValueError('native_collision_worker_failed:'+stderr[-2000:])
            report=json.loads(stdout)
            metadata={k:report.get(k) for k in ('native_module','python','frame_mappings_sha256')}
        else:
            report.update(metadata,status='completed',records={},elapsed_s=0.)
        if session is not None:
            after=session.collision_context(runtime)
            for ref in refs:
                unchanged=(context==after and keys[ref] is not None and
                           keys[ref]==session.collision_key(after,catalog[ref]))
                if ref in cached:
                    if unchanged and session.collision_get(keys[ref]) is not None:report['records'][ref]=cached[ref]
                    else:report['records'][ref]=dict(eligible=False,status='unchecked',reason='source_collision_inputs_changed')
                elif unchanged and ref in report.get('records',{}):
                    value=copy.deepcopy(report['records'][ref]);value['_session_native_context']=metadata
                    stored=session.collision_put(keys[ref],value)
                    if value.get('eligible') is True and not stored:
                        report['records'][ref]=dict(eligible=False,status='unchecked',
                            reason='source_collision_dependency_verification_failed')
                elif keys[ref] is not None and report.get('records',{}).get(ref,{}).get('eligible') is True:
                    report['records'][ref]=dict(eligible=False,status='unchecked',reason='source_collision_inputs_changed')
            report.update(session_cache_hits=sum(bool(v.get('session_cache_hit')) for v in report['records'].values()),
                          native_checks=min(len(missing),max_checks))
    except (OSError,ValueError,KeyError,TypeError) as exc:report['errors'].append(type(exc).__name__+': '+str(exc))
    _write(output/'result.json',report)
    return report


def _worker(path):
    data=json.loads(Path(path).read_text());output=Path(data['output'])
    import asset_collision_qualification as native
    from asset_collision_qualification import qualify_source_candidate
    from source_qualification_cache import make_qualifier, native_cache_dir
    qualifier=make_qualifier(native,native_cache_dir(data,output/'cache'),
                             lookup_only=data.get('lookup_only',False))
    report=dict(schema='rhg.native_collision_filter.v1',status='completed',records={},errors=[],
        policy='unchanged_native_source_solid_v1',geometry_modified=False,
        native_module=str(sys.modules['asset_collision_qualification'].__file__),
        python=sys.executable,frame_mappings_sha256=qualifier.frame_mappings_sha256)
    start=time.monotonic()
    native_context=None;releases=None
    if data.get('resolve_prepared'):
        import native_asset_activation as activation
        from prepared_artifact_cache import lookup_prepared_candidate
        try:
            native_context=activation._native_context(data['runtime'],output)
            releases=activation._release_records(data['runtime']['attribute_release'],
                {c['asset_id'] for c in data['candidates'].values()})
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):
            pass
    for index,(ref,candidate) in enumerate(data['candidates'].items()):
        if index>=data['max_checks']:
            report['records'][ref]=dict(eligible=False,reason='source_collision_budget_pending',status='unchecked');continue
        if data.get('resolve_prepared'):
            try:
                if native_context is None or releases is None:
                    raise ValueError('precheck_native_context_unavailable')
                staged,_=activation._stage_candidate(
                    activation._coerce_candidate(candidate,native_context),
                    releases.get(candidate['asset_id'],[]),data['runtime'])
                candidate=lookup_prepared_candidate(data['runtime'],staged,native_context)
                if candidate is None:
                    raise ValueError('prepared_identity_unavailable')
            except (OSError,ValueError,KeyError,TypeError):
                report['records'][ref]=dict(eligible=False,status='unchecked',reason='prepared_identity_unavailable')
                continue
        _write(output/'progress.json',dict(record_id=ref,asset_id=candidate['asset_id'],
            canonical_path=candidate['canonical_path'],elapsed_s=time.monotonic()-start))
        report['records'][ref]=qualify_source_candidate(candidate,qualifier,fresh_source_verification=True)
    report['shared_cache_hits']=sum(v.get('cache_hit') is True for v in report['records'].values())
    report['lookup_only']=bool(data.get('lookup_only'))
    report['elapsed_s']=round(time.monotonic()-start,3)
    print(json.dumps(report,ensure_ascii=False,allow_nan=False))

if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1]!='--worker':raise SystemExit('Use filter_source_solids API')
    _worker(sys.argv[2])
