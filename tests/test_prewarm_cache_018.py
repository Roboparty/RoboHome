import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
from unittest.mock import Mock

import pytest

ROOT = (Path(__file__).resolve().parents[1] / 'src')
SCRIPT = ROOT.parent / 'tools/collection/prewarm_cache.py'


@pytest.fixture
def target():
    assert SCRIPT.is_file(), 'prewarm CLI has not been implemented'
    spec = importlib.util.spec_from_file_location('prewarm_cache_018', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def test_history_counts_runs_not_rounds_or_sidecars(target, tmp_path):
    data = dict(needs=[dict(entity_id='lamp', role='lamp')], rounds=[
        dict(selected_asset_ids={'lamp': 'a'}),
        dict(selected_asset_ids={'lamp': 'a'}, activation={'assets': [
            dict(asset_id='rejected', activation_status='failed')]})])
    write(tmp_path / 'one/dynamic_selection.json', data)
    write(tmp_path / 'one/candidate_domains.json', data)
    write(tmp_path / 'two/dynamic_selection.json', data)
    # A final selection supersedes provisional dynamic rounds in the same run.
    write(tmp_path / 'two/selection.json', dict(entities=[
        dict(entity_id='lamp', role='lamp', selected=[dict(asset_id='b')])]))
    write(tmp_path / 'three/selection.json', dict(entities=[
        dict(entity_id='l1', role='lamp', selected=[dict(asset_id='a')]),
        dict(entity_id='l2', role='lamp', selected=[dict(asset_id='a')])]))
    write(tmp_path / 'broken/selection.json', ['unsupported'])
    (tmp_path / 'bad').mkdir()
    (tmp_path / 'bad/selection.json').write_text('{')
    rows, notes = target.history_frequencies(tmp_path)
    assert [(r['asset_id'], r['role'], r['frequency']) for r in rows] == [
        ('a', 'lamp', 2), ('b', 'lamp', 1)]
    assert len(notes) == 2


@pytest.mark.parametrize('data', [dict(needs=[], rounds=[None]),
                                 dict(needs=[None], rounds=[]),
                                 dict(needs=None, rounds=[])])
def test_malformed_nested_history_is_reported_and_other_runs_continue(target, tmp_path, data):
    write(tmp_path / 'bad/dynamic_selection.json', data)
    write(tmp_path / 'good/selection.json', dict(entities=[dict(role='sofa', asset_id='a')]))
    rows, notes = target.history_frequencies(tmp_path)
    assert rows == [dict(asset_id='a', role='sofa', frequency=1)]
    assert len(notes) == 1
    assert 'bad/dynamic_selection.json' in notes[0]['path']


def test_current_index_pins_history_and_skips_missing(target):
    frequencies = [dict(asset_id='old', role='lamp', frequency=3),
                   dict(asset_id='a', role='sofa', frequency=2)]
    def retrieve(index, needs, **kwargs):
        assert index == Path('/index')
        assert kwargs['appearance_index'] == '/appearance'
        assert kwargs['batch_size'] == 1
        return dict(status='ok', needs=[dict(entity_id=n['entity_id'], hits=(
            [] if n['asset_id'] == 'old' else [dict(asset_id='a', raw_record_json='CURRENT')]))
            for n in needs])
    rows, notes = target.choose_candidates(dict(retrieval_index='/index',
        appearance_index='/appearance'), frequencies, limit=5, top_k=2,
        roles=['lamp'], retrieve=retrieve)
    assert len(rows) == 1
    assert rows[0]['raw_record_json'] == 'CURRENT'
    assert rows[0]['role'] == 'sofa'
    assert rows[0]['prewarm_frequency'] == 2
    assert 'old' in str(notes)


def test_no_history_uses_role_top_k_and_deduplicates(target):
    retrieve = Mock(return_value=dict(status='ok', needs=[
        dict(entity_id='role_0', hits=[dict(asset_id='a'), dict(asset_id='b')]),
        dict(entity_id='role_1', hits=[dict(asset_id='a')])]))
    rows, _ = target.choose_candidates(dict(retrieval_index='/idx'), [], limit=3,
        top_k=2, roles=['sofa', 'lamp'], retrieve=retrieve)
    assert [(r['asset_id'], r['role']) for r in rows] == [
        ('a', 'sofa'), ('a', 'lamp'), ('b', 'sofa')]
    assert retrieve.call_args.kwargs['batch_size'] == 2
    assert all('asset_id' not in n for n in retrieve.call_args.args[1])


def test_retrieval_failure_is_not_an_empty_success(target):
    with pytest.raises(ValueError, match='retrieval'):
        target.choose_candidates(dict(retrieval_index='/idx'), [], limit=2,
            top_k=2, roles=['sofa'], retrieve=Mock(return_value=dict(
                status='failed', errors=['bad schema'])))


def test_prewarm_forwards_same_runtime_and_native_api_with_bounded_workers(target, tmp_path, monkeypatch):
    monkeypatch.setattr(target, '_worker_limit', lambda requested: min(requested, 2))
    runtime = dict(artifact_cache_root='/shared', python='native-python',
                   attribute_release='/release', activation_attribute_request={'keep': 1})
    original = dict(runtime)
    barrier = threading.Barrier(2)
    calls = []
    def activate(rt, candidates, output):
        calls.append((rt, candidates, output))
        if len(calls) <= 2:
            barrier.wait(timeout=3)
        aid = candidates[0]['asset_id']
        status = {'a': 'prepared', 'b': 'reused', 'c': 'failed'}[aid]
        return dict(status='completed' if aid != 'c' else 'failed', assets=[
            dict(asset_id=aid, activation_status=status,
                 artifact_cache={'status': status})], errors=[])
    rows = [dict(asset_id=aid, role='lamp') for aid in 'abc']
    report = target.prewarm(runtime, rows, tmp_path, workers=2, activate=activate)
    assert (report['prepared_count'], report['hit_count'], report['failed_count']) == (1, 1, 1)
    assert report['elapsed_s'] >= 0
    assert report['status'] == 'partial'
    assert [r['asset_id'] for r in report['assets']] == list('abc')
    assert all(rt == original and len(c) == 1 for rt, c, out in calls)
    assert len({out for rt, c, out in calls}) == 3
    assert runtime == original


def test_worker_exception_and_empty_report_are_counted_as_failures(target, tmp_path):
    def activate(rt, rows, out):
        if rows[0]['asset_id'] == 'a':
            raise OSError('native worker')
        return dict(status='failed', assets=[], errors=['missing receipt'])
    report = target.prewarm({}, [dict(asset_id='a'), dict(asset_id='b')],
                            tmp_path, workers=1, activate=activate)
    assert report['failed_count'] == 2
    assert report['status'] == 'failed'


def test_dry_run_never_builds_runtime_or_calls_native(target, tmp_path, monkeypatch, capsys):
    from test_collection_tools_004 import write_config
    config = write_config(tmp_path)
    candidate = dict(asset_id='a', role='lamp', prewarm_frequency=0, raw_record_json='not printed')
    monkeypatch.setattr(target, 'choose_candidates', Mock(return_value=([candidate], [])))
    build = Mock(side_effect=AssertionError('dry-run configured native runtime'))
    monkeypatch.setattr(target, 'build_runtime', build)
    warm = Mock(side_effect=AssertionError('dry-run prepared assets'))
    monkeypatch.setattr(target, 'prewarm', warm)
    assert target.main(['--config', str(config), '--dry-run', '--workers', '2']) == 0
    report = json.loads(capsys.readouterr().out)
    assert report['status'] == 'dry_run' and report['selected_count'] == 1
    assert report['hit_count'] is None  # No native identity validation in dry-run.
    assert not (tmp_path / 'artifacts').exists()
    build.assert_not_called()
    warm.assert_not_called()


def test_cli_help_and_invalid_bounds(target):
    result = subprocess.run([sys.executable, str(SCRIPT), '--help'], capture_output=True, text=True)
    assert result.returncode == 0 and '--from-runs' in result.stdout
    with pytest.raises(SystemExit):
        target.main(['--config', 'unused', '--workers', '0'])


def test_real_sqlite_retriever_contract_and_role_top_k(target):
    from test_dynamic_retrieval import DynamicRetrievalTests
    fixture = DynamicRetrievalTests()
    fixture.setUp()
    try:
        raw = fixture.add('current-sofa')
        rows, notes = target.choose_candidates(dict(retrieval_index=str(fixture.path)), [],
            limit=1, top_k=1, roles=['sofa'])
        assert not notes
        assert rows[0]['raw_record_json'] == raw
        assert rows[0]['asset_id'] == 'current-sofa'
        assert rows[0]['role'] == 'sofa'
    finally:
        fixture.doCleanups()


def test_runtime_uses_online_adapters_and_prepared_cache_override(target, tmp_path, monkeypatch):
    import prepare_task_runtime
    import task_scene_pipeline
    import artifact_runtime
    from test_collection_tools_004 import write_config
    config = json.loads(write_config(tmp_path).read_text())
    runtime = dict(python='configured-python', mdl_search_paths=['same-search-path'],
                   canonical_context='kept')
    prepare = Mock(return_value=runtime)
    material = Mock()
    artifact = Mock()
    monkeypatch.setattr(prepare_task_runtime, 'prepare_runtime', prepare)
    monkeypatch.setattr(task_scene_pipeline, 'configure_material_runtime', material)
    monkeypatch.setattr(artifact_runtime, 'configure_artifact_reuse', artifact)
    case = tmp_path / 'case'
    actual = target.build_runtime(config, case)
    assert actual is runtime
    assert actual['python'] == 'configured-python'
    assert actual['mdl_search_paths'] == ['same-search-path']
    assert actual['supplemental_prepared_pool'] == config['prepared_cache']
    assert prepare.call_args.args == (ROOT / 'engine', case, Path(config['rootfs']))
    assert prepare.call_args.kwargs['runtime_template'] == Path(config['runtime_template'])
    assert prepare.call_args.kwargs['prepared_asset_pool'] == Path(config['prepared_asset_pool'])
    assert prepare.call_args.kwargs['collision_frame_mappings'] == Path(config['collision_frame_mappings'])
    material.assert_called_once_with(runtime, config['mdl_sdk_root'], config['mdl_sdk_python'],
                                     material_artifact_index=config['material_artifact_index'])
    artifact.assert_called_once_with(runtime, config['artifact_cache_root'])


def test_real_cli_dry_run_reads_history_current_index_and_writes_only_report(target, tmp_path):
    from test_collection_tools_004 import write_config
    from test_dynamic_retrieval import DynamicRetrievalTests
    fixture = DynamicRetrievalTests()
    fixture.setUp()
    try:
        fixture.add('current-sofa')
        appearance = tmp_path / 'appearance.sqlite3'
        with sqlite3.connect(appearance) as database:
            database.execute('CREATE TABLE records(asset_id, record_id, source_sha256, record_json)')
        config = write_config(tmp_path, retrieval_index=str(fixture.path), appearance_index=str(appearance))
        runs = tmp_path / 'history'
        write(runs / 'run/dynamic_selection.json', dict(needs=[dict(entity_id='e', role='sofa')],
              rounds=[dict(selected_asset_ids={'e': 'current-sofa'})]))
        report = tmp_path / 'plan.json'
        result = subprocess.run([sys.executable, '-B', str(SCRIPT), '--config', str(config),
            '--from-runs', str(runs), '--dry-run', '--limit', '1', '--report', str(report)],
            capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        data = json.loads(result.stdout)
        assert data == json.loads(report.read_text())
        assert data['selection_source'] == 'history'
        assert data['assets'] == [dict(asset_id='current-sofa', role='sofa', prewarm_frequency=1)]
        assert not (tmp_path / 'artifacts').exists()
        assert not (tmp_path / 'runtime.json').exists()
    finally:
        fixture.doCleanups()


def test_worker_count_respects_cpu_affinity(target, monkeypatch):
    monkeypatch.setattr(os, 'sched_getaffinity', lambda _: {0, 1, 2, 3, 4, 5, 6, 7}, raising=False)
    assert target._worker_limit(20) == 2
    assert target._worker_limit(1) == 1
