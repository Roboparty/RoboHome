"""Tests for RoboHome whole-home OVRTX PathTracing integration."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import render_case
import scene_workflow
import ovrtx_render


def _write_verified_case(case: Path) -> None:
    scene_dir = case / 'final' / 'house_001'
    scene_dir.mkdir(parents=True, exist_ok=True)
    (scene_dir / 'house_001.blend').write_bytes(b'blend-fixture')
    manifest = {
        'scene_id': 'house_001',
        'floor_plan': {
            'rooms': [
                {'room_id': 'living', 'room_type': 'living_room', 'bounds_m': [0.0, 0.0, 5.0, 4.0]},
                {'room_id': 'kitchen', 'room_type': 'kitchen', 'bounds_m': [5.0, 0.0, 8.0, 3.0]},
            ]
        },
    }
    (scene_dir / 'composition_manifest.runtime.json').write_text(json.dumps(manifest), encoding='utf-8')
    (case / 'execution_summary.json').write_text(
        json.dumps(
            {
                'exit_code': 0,
                'geometry_passed': True,
                'output_contract_passed': True,
                'final_output': 'final',
            }
        ),
        encoding='utf-8',
    )


def test_normalize_rooms_supports_robohome_and_homeparty_manifests():
    rh_manifest = {
        'floor_plan': {
            'rooms': [
                {'room_id': 'kitchen', 'room_type': 'kitchen', 'bounds_m': [4.0, 0.0, 7.0, 2.5]},
                {'room_id': 'living', 'room_type': 'living', 'bounds_m': [0.0, 0.0, 4.0, 5.0]},
            ]
        }
    }
    rooms = ovrtx_render.normalize_rooms(rh_manifest)
    assert len(rooms) == 2
    assert rooms[0]['type'] == 'kitchen'
    assert rooms[0]['area_m2'] == 7.5
    assert rooms[1]['type'] == 'living_room'

    hp_manifest = {
        'rooms': [
            {'name': 'master', 'type': 'master_bedroom', 'bounds': [0.0, 0.0, 4.0, 4.0], 'area_m2': 16.0},
        ]
    }
    rooms_hp = ovrtx_render.normalize_rooms(hp_manifest)
    assert len(rooms_hp) == 1
    assert rooms_hp[0]['room_id'] == 'master'
    assert rooms_hp[0]['type'] == 'master_bedroom'


def test_default_room_cameras_avoids_blockers_and_filters_views():
    manifest = {
        'floor_plan': {
            'rooms': [
                {'room_id': 'living', 'room_type': 'living_room', 'bounds_m': [0.0, 0.0, 5.0, 4.0]},
                {'room_id': 'kitchen', 'room_type': 'kitchen', 'bounds_m': [5.0, 0.0, 8.0, 3.0]},
            ]
        }
    }
    export_json = {
        'parts': [
            {
                'collections': ['03_Furniture'],
                'lo': [0.2, 0.2, 0.0],
                'hi': [1.0, 1.0, 2.0],
            }
        ]
    }
    cams = ovrtx_render.default_room_cameras(manifest, export_json, width=640, height=360)
    assert [c['name'] for c in cams] == ['room_living', 'room_kitchen']
    # Camera must not sit inside the tall blocker box [0.2, 1.0]^2.
    lx, ly, _ = cams[0]['pos']
    assert not (0.2 <= lx <= 1.0 and 0.2 <= ly <= 1.0)

    filtered = ovrtx_render.default_room_cameras(manifest, export_json, views=['room_kitchen'])
    assert [c['name'] for c in filtered] == ['room_kitchen']


def test_adaptive_iso_scales_inversely_with_albedo():
    bright = {'parts': [{'collections': ['02_Walls_Lower'], 'triangles': 100, 'material': {'rgba': [0.9, 0.9, 0.9, 1.0]}}]}
    dark = {'parts': [{'collections': ['02_Walls_Lower'], 'triangles': 100, 'material': {'rgba': [0.2, 0.2, 0.2, 1.0]}}]}
    iso_bright, alb_bright = ovrtx_render.adaptive_iso_for_house(bright)
    iso_dark, alb_dark = ovrtx_render.adaptive_iso_for_house(dark)
    assert alb_bright > alb_dark
    assert iso_dark > iso_bright
    assert 190.0 <= iso_bright <= 420.0
    assert 190.0 <= iso_dark <= 420.0


def test_scene_workflow_forwards_ovrtx_renderer_flags():
    with patch.dict(os.environ, {}, clear=True), \
            patch('scene_workflow.subprocess.run', return_value=SimpleNamespace(returncode=0)) as run, \
            patch('sys.argv', ['scene_workflow.py', 'render', '--case', 'test-output/case',
                               '--renderer', 'ovrtx', '--samples', '64']):
        assert scene_workflow.main() == 0
    command = run.call_args.args[0]
    assert command[1:3] == ['-B', str(scene_workflow.RENDER_CASE)]
    assert '--renderer' in command and 'ovrtx' in command


def test_render_case_ovrtx_runs_export_then_ovrtx_and_strips_cuda_visible_devices(tmp_path):
    case = tmp_path / 'case'
    _write_verified_case(case)
    calls = []
    envs = []

    def fake_run(command, **kwargs):
        calls.append(command)
        envs.append(dict(kwargs.get('env') or {}))
        if len(calls) == 1:
            export_dir = Path(command[-1])
            export_dir.mkdir(parents=True, exist_ok=True)
            (export_dir / 'export.json').write_text('{}', encoding='utf-8')
            return SimpleNamespace(returncode=0)
        out_dir = Path(command[command.index('--out') + 1])
        out_dir.mkdir(parents=True, exist_ok=True)
        img = out_dir / 'opt_pbr_room_living.jpg'
        img.write_bytes(b'jpg')
        (out_dir / 'camera_manifest.json').write_text(
            json.dumps({'views': [{'name': 'room_living', 'path': img.name}], 'actual_views': ['room_living']}),
            encoding='utf-8',
        )
        (out_dir / 'render_audit.json').write_text(json.dumps({'passed': True}), encoding='utf-8')
        return SimpleNamespace(returncode=0)

    with patch.dict(os.environ, {'CUDA_VISIBLE_DEVICES': '3'}, clear=False), \
            patch.object(render_case.subprocess, 'run', side_effect=fake_run):
        code = render_case.render_case(
            case,
            renderer='ovrtx',
            blender='blender-bin',
            ovrtx_python='ovrtx-py',
            ovrtx_gpu='2',
            samples=64,
            temp_root=tmp_path,
        )
    assert code == 0
    assert len(calls) == 2
    assert str(render_case.EXPORT_PBR_SCRIPT) in calls[0]
    assert str(render_case.OVRTX_SCRIPT) in calls[1]
    assert '--gpu' in calls[1] and calls[1][calls[1].index('--gpu') + 1] == '2'
    assert 'CUDA_VISIBLE_DEVICES' not in envs[1]
    summary = json.loads((case / 'renders' / 'ovrtx_presentation' / 'render_summary.json').read_text(encoding='utf-8'))
    assert summary['return_code'] == 0
    assert summary['parameters']['renderer'] == 'ovrtx'
    assert summary['views'] == ['room_living']


def test_collect_one_build_commands_supports_optional_ovrtx_renderer(tmp_path):
    import importlib.util
    collect_path = Path(__file__).resolve().parents[1] / 'tools/collection/collect_one.py'
    spec = importlib.util.spec_from_file_location('collect_one_ovrtx_test', collect_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    base_cfg = {
        'blender': str(tmp_path / 'blender'),
        'rootfs': str(tmp_path / 'rootfs'),
        'runtime_template': str(tmp_path / 'rt.json'),
        'collision_frame_mappings': str(tmp_path / 'cfm.json'),
        'prepared_asset_pool': str(tmp_path / 'pool.json'),
        'supplemental_prepared_pool': str(tmp_path / 'supp.json'),
        'prepared_cache': str(tmp_path / 'cache.json'),
        'retrieval_index': str(tmp_path / 'ret.db'),
        'appearance_index': str(tmp_path / 'app.db'),
        'attribute_release': str(tmp_path / 'attr.jsonl'),
        'mdl_sdk_root': str(tmp_path / 'mdl'),
        'mdl_sdk_python': str(tmp_path / 'mdl_py'),
        'material_artifact_index': str(tmp_path / 'mat.json'),
        'artifact_cache_root': str(tmp_path / 'acache'),
        'digest_cache': str(tmp_path / 'digest'),
    }
    default_cmds = mod.build_commands(
        base_cfg, case_id='c1', seed=1, case=tmp_path / 'case', dataset=tmp_path / 'ds',
        log=tmp_path / 'log', worker_meta=tmp_path / 'meta.json', library=str(tmp_path / 'lib.json'),
        device='GPU', gpu='2', cpus=None,
    )
    assert '--renderer' not in default_cmds['render_presentation']
    assert '--gpu-backend' in default_cmds['render_presentation']

    ovrtx_py = str(tmp_path / 'ovrtx_py')
    ovrtx_cfg = dict(
        base_cfg,
        presentation_renderer='ovrtx',
        ovrtx_python=ovrtx_py,
        ovrtx_mode='PathTracing',
        ovrtx_cache=str(tmp_path / 'ovrtx_cache'),
    )
    ovrtx_cmds = mod.build_commands(
        ovrtx_cfg, case_id='c2', seed=1, case=tmp_path / 'case', dataset=tmp_path / 'ds',
        log=tmp_path / 'log', worker_meta=tmp_path / 'meta.json', library=str(tmp_path / 'lib.json'),
        device='GPU', gpu='3', cpus=None,
    )
    cmd = ovrtx_cmds['render_presentation']
    assert '--renderer' in cmd and cmd[cmd.index('--renderer') + 1] == 'ovrtx'
    assert '--ovrtx-gpu' in cmd and cmd[cmd.index('--ovrtx-gpu') + 1] == '3'
    assert '--ovrtx-python' in cmd and cmd[cmd.index('--ovrtx-python') + 1] == ovrtx_py
    assert '--ovrtx-mode' in cmd and cmd[cmd.index('--ovrtx-mode') + 1] == 'PathTracing'
    assert '--gpu-backend' not in cmd
