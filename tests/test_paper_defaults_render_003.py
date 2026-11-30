"""Task 003: paper defaults, saved window scenery and case rendering."""
import json
import os
import contextlib
import copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import render_case
import scene_workflow
import task_scene_pipeline
from residential_profile import apply_policy, load_profile


PAPER_DEFAULTS = {
    'RHG_ROOM_SEARCH_BUDGETS': '{"bath":{"max_nodes_per_room":20000}}',
    'RHG_ENVELOPE_LAYOUT': '1',
    'RHG_LAYOUT_RULES': 'proposed',
    'RHG_DOOR_LEAF_FALLBACK_POLICY': 'open_internal_v1',
    'RHG_RECOVERY_SEARCH_BUDGET_POLICY': 'shared_recovery_budget_v1',
    'RHG_LAYOUT_RECOVERY_POLICY': 'stable_group_v1',
    'RHG_SUPPORT_COLLISION_OMISSION_POLICY': 'decorative_lamp_v1',
    'RHG_EARLY_OMISSION_MIN_ATTEMPTS': '2',
    'RHG_RECOVERY_SOLVE_CAP_S': '240',
}


def test_paper_defaults_are_injected_and_explicit_values_win():
    with patch.dict(os.environ, {}, clear=True):
        scene_workflow.configure_oss_defaults()
        assert {key: os.environ[key] for key in PAPER_DEFAULTS} == PAPER_DEFAULTS
    with patch.dict(os.environ, {**PAPER_DEFAULTS, 'RHG_LAYOUT_RULES': 'legacy'}, clear=True):
        scene_workflow.configure_oss_defaults()
        assert os.environ['RHG_LAYOUT_RULES'] == 'legacy'
    with patch.dict(os.environ, {'RHG_LEGACY_DEFAULTS': '1'}, clear=True):
        scene_workflow.configure_oss_defaults()
        assert not any(key in os.environ for key in PAPER_DEFAULTS)
        assert 'RHG_WINDOW_SCENERY' not in os.environ


def test_scene_workflow_render_forwards_to_render_case():
    with patch.dict(os.environ, {}, clear=True), \
            patch('scene_workflow.subprocess.run', return_value=SimpleNamespace(returncode=0)) as run, \
            patch('sys.argv', ['scene_workflow.py', 'render', '--case', 'test-output/case', '--profile', 'overview']):
        assert scene_workflow.main() == 0
    command = run.call_args.args[0]
    assert command[1:3] == ['-B', str(scene_workflow.RENDER_CASE)]
    assert command[3:] == ['--case', 'test-output/case', '--profile', 'overview']


def test_scene_workflow_render_forwards_views_to_render_case():
    with patch.dict(os.environ, {}, clear=True), \
            patch('scene_workflow.subprocess.run', return_value=SimpleNamespace(returncode=0)) as run, \
            patch('sys.argv', ['scene_workflow.py', 'render', '--case', 'test-output/case',
                               '--views', 'diagnostic_top,diagnostic_living_human_view']):
        assert scene_workflow.main() == 0
    command = run.call_args.args[0]
    assert command[3:] == ['--case', 'test-output/case',
                           '--views', 'diagnostic_top,diagnostic_living_human_view']


def test_render_case_forwards_views_and_records_actual_view_names(tmp_path):
    case = tmp_path / 'case'
    _write_case(case)
    calls = []

    def fake_blender(command, **kwargs):
        calls.append(command)
        copied_scene = Path(command[command.index('--scene') + 1])
        image = copied_scene / 'living.png'
        image.write_bytes(b'png')
        (copied_scene / 'camera_manifest.json').write_text(json.dumps({
            'views': [{'name': 'diagnostic_top', 'path': str(image)},
                      {'name': 'diagnostic_living_human_view', 'path': str(image)}],
        }))
        (copied_scene / 'render_audit.json').write_text(json.dumps({'passed': True}))
        return SimpleNamespace(returncode=0)

    with patch.object(render_case.subprocess, 'run', side_effect=fake_blender):
        assert render_case.render_case(
            case, blender='/blender', views=['diagnostic_top', 'diagnostic_living_human_view'],
            temp_root=tmp_path) == 0
    command = calls[0]
    index = command.index('--views')
    assert command[index + 1] == 'diagnostic_top,diagnostic_living_human_view'
    summary = json.loads((case / 'renders' / 'presentation' / 'render_summary.json').read_text())
    assert summary['views'] == ['diagnostic_top', 'diagnostic_living_human_view']


def test_prepare_window_scenery_defaults_without_profile_and_honors_zero_switch():
    runtime = {'window_scenery': None}
    task_scene_pipeline.configure_window_scenery(runtime, residential_profile=None, environment={})
    assert runtime['window_scenery'] == str((task_scene_pipeline.ROOT / 'window_scenery.json').resolve())
    runtime = {'window_scenery': '/existing.json'}
    task_scene_pipeline.configure_window_scenery(runtime, residential_profile=None,
                                                  environment={'RHG_WINDOW_SCENERY': '0'})
    assert runtime['window_scenery'] is None


def test_prepare_writes_default_window_scenery_before_dynamic_selection(tmp_path):
    import dynamic_selection
    import prepare_task_runtime
    import style_sources
    from task_scene_setup import residential_plan
    engine = Path(dynamic_selection.__file__).resolve().parent / 'engine'

    scene = tmp_path / 'layout' / 'fullhome_asset_v16_000'
    scene.mkdir(parents=True)
    floor_plan = residential_plan()
    (scene / 'fullhome_asset_v16_000.blend').write_bytes(b'fixture')
    (scene / 'composition_manifest.runtime.json').write_text(json.dumps({'floor_plan': floor_plan}))
    captured = {}

    def stop_at_domains(runtime, request, spec, folder, **kwargs):
        captured['runtime'] = copy.deepcopy(runtime)
        raise RuntimeError('stop before asset selection')

    yaml = SimpleNamespace(safe_load=lambda text: {'robots': {'g1': {}}})
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.dict('sys.modules', yaml=yaml))
        stack.enter_context(patch.object(task_scene_pipeline, 'ENGINE', engine))
        stack.enter_context(patch('generation_dependencies.validate_generation_dependencies', return_value={}))
        stack.enter_context(patch.object(prepare_task_runtime, 'prepare_runtime',
                                         return_value={'annotation_index': 'fixture', 'blender': 'unused'}))
        stack.enter_context(patch.object(style_sources, 'resolve_appearance_index', return_value=None))
        stack.enter_context(patch.object(dynamic_selection, 'prepare_dynamic_domains', side_effect=stop_at_domains))
        stack.enter_context(patch('scene_input.parse_text_requirements', return_value={}))
        stack.enter_context(patch('scene_input.plan_matches_requirements', return_value=True))
        stack.enter_context(patch('task_scene_pipeline.parse_text_scene', return_value={
            'seed': 1, 'entities': [], 'tasks': [], 'constraints': {}}))
        stack.enter_context(patch('task_scene_pipeline.compile_native_inputs', return_value={'request': {
            'entities': [], 'search': {}, 'furniture': [], 'constraints': {}, 'task_text': 'fixture'}}))
        for module, name in [('task_scene_pipeline.configure_scene', None)]:
            if name is None:
                stack.enter_context(patch(module, side_effect=lambda value, *a, **kw: value))
        for target in ('furnishing_adapter.align_to_shell', 'furnishing_adapter.restore_furnishing_fields',
                       'full_furnishing.enrich_furnishing', 'appearance_requirements.apply_appearance_requirements',
                       'full_furnishing_layout.furnished_anchors', 'living_seating_zone.declare_seating_zone'):
            stack.enter_context(patch(target, side_effect=lambda value, *a, **kw: value))
        with pytest.raises(RuntimeError, match='stop before asset selection'):
            task_scene_pipeline.prepare(tmp_path, tmp_path, seed=1)
    assert captured['runtime']['window_scenery'] == str((task_scene_pipeline.ROOT / 'window_scenery.json').resolve())
    assert json.loads((tmp_path / 'runtime.json').read_text())['window_scenery'] == captured['runtime']['window_scenery']
    runtime = {'window_scenery': None}
    task_scene_pipeline.configure_window_scenery(runtime, residential_profile='balanced_visual_v1',
                                                  environment={})
    assert runtime['window_scenery'] is None


def test_residential_recovery_overrides_preserve_runtime_and_validate_elapsed():
    profile = load_profile()
    runtime = {'layout_recovery_budget': {'max_attempts': 17, 'max_elapsed_s': 1800}}
    receipt = apply_policy({}, runtime, profile, {})
    assert runtime['layout_recovery_budget'] == {'max_attempts': 5, 'max_elapsed_s': 900,
                                                  'search_policy': 'shared_recovery_budget_v1'}
    assert receipt['recovery_overrides'] == {}

    runtime = {'layout_recovery_budget': {'max_attempts': 17, 'max_elapsed_s': 1800}}
    receipt = apply_policy({}, runtime, profile, {'RHG_RECOVERY_MAX_ATTEMPTS': '17'})
    assert runtime['layout_recovery_budget'] == {'max_attempts': 17, 'max_elapsed_s': 900,
                                                  'search_policy': 'shared_recovery_budget_v1'}
    assert receipt['recovery_overrides'] == {'max_attempts': 'RHG_RECOVERY_MAX_ATTEMPTS'}

    runtime = {'layout_recovery_budget': {'max_attempts': 17, 'max_elapsed_s': 1800}}
    receipt = apply_policy({}, runtime, profile, {'RHG_RECOVERY_MAX_ELAPSED_S': '1800'})
    assert runtime['layout_recovery_budget'] == {'max_attempts': 5, 'max_elapsed_s': 1800,
                                                  'search_policy': 'shared_recovery_budget_v1'}
    assert receipt['recovery_overrides'] == {'max_elapsed_s': 'RHG_RECOVERY_MAX_ELAPSED_S'}

    runtime = {'layout_recovery_budget': {'max_attempts': 17, 'max_elapsed_s': 1800}}
    receipt = apply_policy({}, runtime, profile,
                           {'RHG_RECOVERY_MAX_ATTEMPTS': '17', 'RHG_RECOVERY_MAX_ELAPSED_S': '1800'})
    assert runtime['layout_recovery_budget'] == {'max_attempts': 17, 'max_elapsed_s': 1800,
                                                  'search_policy': 'shared_recovery_budget_v1'}
    assert receipt['recovery_overrides'] == {
        'max_attempts': 'RHG_RECOVERY_MAX_ATTEMPTS',
        'max_elapsed_s': 'RHG_RECOVERY_MAX_ELAPSED_S',
    }
    with pytest.raises(ValueError):
        apply_policy({}, {'layout_recovery_budget': {'max_attempts': 2}}, profile,
                     {'RHG_RECOVERY_MAX_ELAPSED_S': '0'})
    with pytest.raises(ValueError):
        apply_policy({}, {'layout_recovery_budget': {'max_attempts': 2}}, profile,
                     {'RHG_RECOVERY_MAX_ELAPSED_S': '21601'})


def _write_case(case, *, exit_code=0, geometry=True, contract=True):
    output = case / 'execution' / 'attempt_01' / 'generated' / 'fullhome_asset_v16_000'
    output.mkdir(parents=True)
    manifest = output / 'composition_manifest.runtime.json'
    manifest.write_text(json.dumps({'scene_id': 'fullhome_asset_v16_000', 'joint_request': None}))
    (output / 'fullhome_asset_v16_000.blend').write_bytes(b'blend')
    (case / 'execution_summary.json').write_text(json.dumps({
        'exit_code': exit_code, 'geometry_passed': geometry,
        'output_contract_passed': contract, 'final_output': str(output.parent.parent.parent),
    }))
    (case / 'runtime.json').write_text(json.dumps({'library_root': '/library'}))
    return output


def _write_recovery_case(case, *, result_flags=None, include_result=True):
    final_output = case / 'layout_recovery' / 'attempt_005' / 'execution'
    scenes = []
    for round_name, attempt_name, scene_name in (
            ('round_01', 'attempt_001', 'scene_a'),
            ('round_02', 'attempt_002', 'scene_b')):
        scene = final_output / 'chain' / round_name / attempt_name / 'generated' / scene_name
        scene.mkdir(parents=True)
        (scene / 'composition_manifest.runtime.json').write_text(
            json.dumps({'scene_id': scene_name, 'joint_request': None}))
        (scene / f'{scene_name}.blend').write_bytes(b'blend')
        scenes.append(scene)
    (case / 'execution_summary.json').write_text(json.dumps({
        'exit_code': 0,
        'geometry_passed': True,
        'output_contract_passed': True,
        'final_output': str(final_output),
    }))
    (case / 'runtime.json').write_text(json.dumps({'library_root': '/library'}))
    if include_result:
        flags = result_flags or {
            'full_geometry_passed': True,
            'geometry_passed': True,
            'output_contract_passed': True,
        }
        result = {
            'generated_manifest': str(
                scenes[1].joinpath('composition_manifest.runtime.json').relative_to(final_output / 'chain')),
            'generation_executed': True,
            **flags,
        }
        result_path = final_output / 'chain' / 'result.json'
        result_path.parent.mkdir(parents=True, exist_ok=True)
        result_path.write_text(json.dumps(result))
    return final_output, scenes


def _fake_render(command, **kwargs):
    copied_scene = Path(command[command.index('--scene') + 1])
    image = copied_scene / 'render.png'
    image.write_bytes(b'png')
    (copied_scene / 'camera_manifest.json').write_text(json.dumps({'views': [{'path': str(image)}]}))
    (copied_scene / 'render_audit.json').write_text(json.dumps({'passed': True}))
    return SimpleNamespace(returncode=0)


@pytest.mark.parametrize(
    'device,gpu_backend,environment,expected',
    [('GPU', None, {}, 'CUDA'),
     ('GPU', None, {'RHG_GPU_BACKEND': 'OPTIX'}, 'OPTIX'),
     ('GPU', 'CUDA', {'RHG_GPU_BACKEND': 'OPTIX'}, 'CUDA'),
     ('CPU', 'OPTIX', {'RHG_GPU_BACKEND': 'OPTIX'}, None)],
)
def test_render_case_resolves_gpu_backend_and_records_actual_value(
        tmp_path, device, gpu_backend, environment, expected):
    case = tmp_path / device.lower()
    _write_case(case)
    calls = []

    def fake_blender(command, **kwargs):
        calls.append(command)
        return _fake_render(command, **kwargs)

    with patch.dict(os.environ, environment, clear=True), \
            patch.object(render_case.subprocess, 'run', side_effect=fake_blender):
        assert render_case.render_case(case, blender='/blender', device=device,
                                       gpu_backend=gpu_backend, temp_root=tmp_path) == 0
    command = calls[0]
    summary = json.loads((case / 'renders' / 'presentation' / 'render_summary.json').read_text())
    assert summary['parameters']['gpu_backend'] == expected
    if expected is None:
        assert '--gpu-backend' not in command
    else:
        index = command.index('--gpu-backend')
        assert command[index + 1] == expected


def test_render_case_prefers_chain_result_manifest_over_multiple_generated_manifests(tmp_path):
    case = tmp_path / 'case'
    _, scenes = _write_recovery_case(case)
    with patch.object(render_case.subprocess, 'run', side_effect=_fake_render):
        assert render_case.render_case(case, blender='/blender', temp_root=tmp_path) == 0
    summary = json.loads((case / 'renders' / 'presentation' / 'render_summary.json').read_text())
    assert summary['selected_by'] == 'chain_result'
    assert summary['selected_manifest'] == str(scenes[1] / 'composition_manifest.runtime.json')
    assert summary['scene_path'] == str(scenes[1])


def test_render_case_rejects_chain_result_without_verified_flags(tmp_path):
    case = tmp_path / 'case'
    _write_recovery_case(case, result_flags={
        'full_geometry_passed': False,
        'geometry_passed': False,
        'output_contract_passed': True,
    })
    assert render_case.main(['--case', str(case), '--blender', '/blender']) != 0


def test_render_case_falls_back_to_unique_generated_manifest(tmp_path):
    case = tmp_path / 'case'
    scene = _write_case(case)
    with patch.object(render_case.subprocess, 'run', side_effect=_fake_render):
        assert render_case.render_case(case, blender='/blender', temp_root=tmp_path) == 0
    summary = json.loads((case / 'renders' / 'presentation' / 'render_summary.json').read_text())
    assert summary['selected_by'] == 'unique_glob'
    assert summary['selected_manifest'] == str(scene / 'composition_manifest.runtime.json')


def test_render_case_selects_final_scene_copies_images_and_cleans_temp_copy(tmp_path):
    case = tmp_path / 'case'
    scene = _write_case(case)
    calls = []

    def fake_blender(command, **kwargs):
        calls.append(command)
        copied_scene = Path(command[command.index('--scene') + 1])
        (copied_scene / 'fullhome_asset_v16_000.png').write_bytes(b'png')
        (copied_scene / 'camera_manifest.json').write_text(json.dumps({
            'views': [{'path': str(copied_scene / 'fullhome_asset_v16_000.png')}]
        }))
        (copied_scene / 'render_audit.json').write_text(json.dumps({'passed': True}))
        return SimpleNamespace(returncode=0)

    with patch.object(render_case.subprocess, 'run', side_effect=fake_blender):
        code = render_case.render_case(case, blender='/blender', temp_root=tmp_path)
    assert code == 0
    output = case / 'renders' / 'presentation'
    assert (output / 'fullhome_asset_v16_000.png').is_file()
    assert (output / 'camera_manifest.json').is_file()
    assert (output / 'render_audit.json').is_file()
    summary = json.loads((output / 'render_summary.json').read_text())
    assert summary['return_code'] == 0
    assert calls and '--window-scenery' not in calls[0]
    helpers_dir = Path(calls[0][calls[0].index('--helpers-dir') + 1])
    render_module = Path(calls[0][calls[0].index('--render-module') + 1])
    assert helpers_dir == render_case.ROOT / 'engine/source/scripts/internal/scene_generation'
    assert (helpers_dir / 'build_native_shell_blender_v16_1g.py').is_file()
    assert render_module == render_case.RENDER_MODULE
    assert render_module.is_file()
    assert not list(tmp_path.glob('rhg-render-*'))


@pytest.mark.parametrize('exit_code,geometry,contract', [(1, True, True), (0, False, True), (0, True, False)])
def test_render_case_rejects_failed_execution_summary(tmp_path, exit_code, geometry, contract):
    case = tmp_path / 'case'
    _write_case(case, exit_code=exit_code, geometry=geometry, contract=contract)
    with pytest.raises(render_case.RenderCaseError):
        render_case.render_case(case, blender='/blender', temp_root=tmp_path)


def test_render_case_returns_nonzero_when_blender_or_images_fail(tmp_path):
    case = tmp_path / 'case'
    _write_case(case)
    with patch.object(render_case.subprocess, 'run', return_value=SimpleNamespace(returncode=7)):
        assert render_case.render_case(case, blender='/blender', temp_root=tmp_path) != 0

    def no_images(command, **kwargs):
        copied_scene = Path(command[command.index('--scene') + 1])
        (copied_scene / 'camera_manifest.json').write_text(json.dumps({'views': []}))
        (copied_scene / 'render_audit.json').write_text(json.dumps({'passed': True}))
        return SimpleNamespace(returncode=0)

    with patch.object(render_case.subprocess, 'run', side_effect=no_images):
        assert render_case.render_case(case, blender='/blender', temp_root=tmp_path) != 0


def test_render_load_contract_read_only_skips_assembly_input(tmp_path):
    from engine.source.scripts.internal.scene_generation.real_assets import blender_replace_render
    from engine.source.scripts.internal.scene_generation.real_assets.metric_layout_freeze import fingerprint

    scene = tmp_path / 'scene'
    scene.mkdir()
    composition = {'scene_id': 'scene', 'joint_request': {'sha256': 'request'}, 'entities': []}
    (scene / 'composition_manifest.runtime.json').write_text(json.dumps(composition))
    (scene / 'SceneManifest.v16.json').write_text(json.dumps({'rooms': []}))
    (scene / 'asset_binding_report.json').write_text(json.dumps({}))
    spec = {'schema': 'rhg.frozen_metric_layout.v1', 'entities': []}
    (scene / 'metric_layout_spec.json').write_text(json.dumps(spec))
    (scene / 'metric_freeze_receipt.json').write_text(json.dumps({'metric_layout_sha256': fingerprint(spec)}))
    with patch('engine.source.scripts.internal.scene_generation.real_assets.metric_layout_freeze.assembly_input',
               side_effect=AssertionError('assembly gate called')):
        loaded, _, _ = blender_replace_render.load_contract(scene, read_only=True)
    assert loaded == composition


def test_execute_render_combines_generation_and_render_codes(tmp_path):
    import task_scene_pipeline as pipeline
    for render_code, expected in ((0, 0), (1, 1)):
        case = tmp_path / str(render_code)
        case.mkdir()
        output = case / 'execution'
        with patch.dict(os.environ, {}, clear=True), \
                patch('generation_dependencies.validate_generation_dependencies', return_value={}), \
                patch('layout_recovery.execute_with_recovery', return_value=0), \
                patch.object(pipeline, 'final_execution_exit_code', return_value=0), \
                patch('render_case.render_case', return_value=render_code), \
                patch('sys.argv', ['task_scene_pipeline.py', 'execute', '--case', str(case), '--output', str(output), '--render']):
            assert pipeline.main() == expected


def test_render_case_shallow_copy_links_large_inputs_and_copies_small_files(tmp_path):
    case = tmp_path / 'case'
    scene = _write_case(case)
    blend = next(scene.glob('*.blend'))
    blend.write_bytes(b'b' * (1024 * 1024))
    texture = scene / 'textures' / 'wall.png'
    texture.parent.mkdir()
    texture.write_bytes(b't' * (1024 * 1024))
    small = scene / 'textures' / 'small.png'
    small.write_bytes(b's' * (1024 * 1024 - 1))
    (scene / 'empty').mkdir()
    temporary = []

    def fake_blender(command, **kwargs):
        copied = Path(command[command.index('--scene') + 1])
        temporary.append(copied.parent)
        assert copied.parent.parent == scene.parent
        assert copied.parent.name.startswith(f'.render_tmp_{os.getpid()}_')
        for source in (blend, texture):
            assert source.samefile(copied / source.relative_to(scene))
        for source in (small, scene / 'composition_manifest.runtime.json'):
            target = copied / source.relative_to(scene)
            assert not source.samefile(target)
            assert source.read_bytes() == target.read_bytes()
        assert (copied / 'empty').is_dir()
        return _fake_render(command, **kwargs)

    with patch.object(render_case.subprocess, 'run', side_effect=fake_blender):
        assert render_case.render_case(case, blender='/blender') == 0
    summary = json.loads((case / 'renders/presentation/render_summary.json').read_text())
    assert summary['copy_mode'] == 'hardlink'
    assert summary['blend_sha256_before'] == summary['blend_sha256_after']
    assert temporary and all(not path.exists() for path in temporary)


def test_render_case_shallow_copy_isolates_all_render_write_targets(tmp_path):
    case = tmp_path / 'case'
    scene = _write_case(case)
    names = ['camera_manifest.json', 'render_audit.json',
             'render_progress.json', 'render_timing.json']
    names += [name + '.tmp' for name in names]
    names += ['fullhome_asset_v16_000_diagnostic_top.png',
              'exposure_scout/diagnostic_top.exr',
              'exposure_scout/diagnostic_top_EV+0.00.png']
    original = b'original' * (1024 * 1024 // 8 + 1)
    for name in names:
        path = scene / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(original)

    def fake_blender(command, **kwargs):
        copied = Path(command[command.index('--scene') + 1])
        for name in names:
            assert not (scene / name).samefile(copied / name)
            (copied / name).write_bytes(b'rendered')
        return _fake_render(command, **kwargs)

    with patch.object(render_case.subprocess, 'run', side_effect=fake_blender):
        assert render_case.render_case(case, blender='/blender') == 0
    assert all((scene / name).read_bytes() == original for name in names)


@pytest.mark.parametrize('error_name', ['EXDEV', 'EACCES'])
def test_render_case_shallow_copy_falls_back_on_link_errors(tmp_path, error_name):
    import errno

    case = tmp_path / 'case'
    scene = _write_case(case)
    blend = next(scene.glob('*.blend'))
    blend.write_bytes(b'b' * (1024 * 1024))
    temporary = []

    def fake_blender(command, **kwargs):
        copied = Path(command[command.index('--scene') + 1])
        temporary.append(copied.parent)
        assert copied.parent.parent == tmp_path
        target = copied / blend.name
        assert not blend.samefile(target)
        assert blend.read_bytes() == target.read_bytes()
        return _fake_render(command, **kwargs)

    with patch.object(render_case.os, 'link', side_effect=OSError(getattr(errno, error_name), 'link failed')) as link, \
            patch.object(render_case.subprocess, 'run', side_effect=fake_blender):
        assert render_case.render_case(case, blender='/blender', temp_root=tmp_path) == 0
    assert link.call_count == 1
    summary = json.loads((case / 'renders/presentation/render_summary.json').read_text())
    assert summary['copy_mode'] == 'copy'
    assert temporary and all(not path.exists() for path in temporary)


def test_render_case_records_partial_link_fallback(tmp_path):
    import errno

    case = tmp_path / 'case'
    scene = _write_case(case)
    blend = next(scene.glob('*.blend'))
    blend.write_bytes(b'b' * (1024 * 1024))
    texture = scene / 'texture.bin'
    texture.write_bytes(b't' * (1024 * 1024))
    actual_link = os.link

    def link_except_texture(source, target):
        if Path(source).name == texture.name:
            raise OSError(errno.EXDEV, 'cross-device link')
        return actual_link(source, target)

    def fake_blender(command, **kwargs):
        copied = Path(command[command.index('--scene') + 1])
        assert blend.samefile(copied / blend.name)
        assert not texture.samefile(copied / texture.name)
        return _fake_render(command, **kwargs)

    with patch.object(render_case.os, 'link', side_effect=link_except_texture), \
            patch.object(render_case.subprocess, 'run', side_effect=fake_blender):
        assert render_case.render_case(case, blender='/blender') == 0
    summary = json.loads((case / 'renders/presentation/render_summary.json').read_text())
    assert summary['copy_mode'] == 'mixed'


@pytest.mark.parametrize('fallback', [False, True])
@pytest.mark.parametrize('failure', [None, 7, 'exception'])
def test_render_case_rejects_source_blend_changes_and_cleans_temp(tmp_path, fallback, failure):
    import errno
    import subprocess

    case = tmp_path / 'case'
    scene = _write_case(case)
    blend = next(scene.glob('*.blend'))
    blend.write_bytes(b'b' * (1024 * 1024))
    temporary = []

    def fake_blender(command, **kwargs):
        copied = Path(command[command.index('--scene') + 1])
        temporary.append(copied.parent)
        target = blend if fallback else copied / blend.name
        target.write_bytes(b'changed source blend')
        if failure == 'exception':
            raise subprocess.SubprocessError('Blender failed')
        if failure is not None:
            return SimpleNamespace(returncode=failure)
        return _fake_render(command, **kwargs)

    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(render_case.subprocess, 'run', side_effect=fake_blender))
        if fallback:
            stack.enter_context(patch.object(render_case.os, 'link', side_effect=OSError(errno.EXDEV, 'cross-device link')))
        with pytest.raises(render_case.RenderCaseError, match='Source.*blend.*changed'):
            render_case.render_case(case, blender='/blender')
    summary = json.loads((case / 'renders/presentation/render_summary.json').read_text())
    assert summary['return_code'] == 2
    assert summary['blend_sha256_before'] != summary['blend_sha256_after']
    assert summary['images'] == []
    assert temporary and all(not path.exists() for path in temporary)


@pytest.mark.parametrize('failure', [None, 7, 'exception', 'audit'])
def test_render_case_records_stage_timings_and_cleans_temp_on_failure(tmp_path, failure):
    import subprocess

    case = tmp_path / 'case'
    scene = _write_case(case)
    temporary = []
    clock = [0.0]
    actual_copytree = render_case.shutil.copytree
    actual_copy2 = render_case.shutil.copy2

    def copy_scene(*args, **kwargs):
        result = actual_copytree(*args, **kwargs)
        clock[0] += 2.0
        return result

    def collect_file(source, target, **kwargs):
        if Path(target).parent == case / 'renders/presentation':
            clock[0] += 1.0
        return actual_copy2(source, target, **kwargs)

    def fake_blender(command, **kwargs):
        copied = Path(command[command.index('--scene') + 1])
        temporary.append(copied.parent)
        clock[0] += 5.0
        if failure == 'exception':
            raise subprocess.SubprocessError('Blender failed')
        if failure == 7:
            return SimpleNamespace(returncode=7)
        result = _fake_render(command, **kwargs)
        if failure == 'audit':
            (copied / 'render_audit.json').write_text(json.dumps({'passed': False}))
        return result

    with patch.object(render_case.time, 'monotonic', side_effect=lambda: clock[0]), \
            patch.object(render_case.shutil, 'copytree', side_effect=copy_scene), \
            patch.object(render_case.shutil, 'copy2', side_effect=collect_file), \
            patch.object(render_case.subprocess, 'run', side_effect=fake_blender):
        code = render_case.render_case(case, blender='/blender')
    assert code == (0 if failure is None else 1)
    summary = json.loads((case / 'renders/presentation/render_summary.json').read_text())
    assert summary['copy_s'] == 2.0
    assert summary['blender_s'] == 5.0
    assert summary['collect_s'] == (3.0 if failure is None else 2.0 if failure == 'audit' else 0.0)
    assert temporary and all(not path.exists() for path in temporary)
    assert next(scene.glob('*.blend')).read_bytes() == b'blend'


def test_render_case_cleans_partial_copy_before_blender_starts(tmp_path):
    case = tmp_path / 'case'
    scene = _write_case(case)
    blend = next(scene.glob('*.blend'))
    blend.write_bytes(b'b' * (1024 * 1024))
    actual_copytree = render_case.shutil.copytree
    temporary = []

    def fail_after_copy(source, destination, **kwargs):
        actual_copytree(source, destination, **kwargs)
        temporary.append(Path(destination).parent)
        assert blend.samefile(Path(destination) / blend.name)
        raise OSError('copy failed')

    with patch.object(render_case.shutil, 'copytree', side_effect=fail_after_copy), \
            patch.object(render_case.subprocess, 'run') as run:
        assert render_case.render_case(case, blender='/blender') == 1
    run.assert_not_called()
    summary = json.loads((case / 'renders/presentation/render_summary.json').read_text())
    assert summary['error'] == 'copy failed'
    assert summary['copy_s'] >= 0.0
    assert summary['blender_s'] == summary['collect_s'] == 0.0
    assert temporary and all(not path.exists() for path in temporary)
    assert blend.read_bytes() == b'b' * (1024 * 1024)
