"""Render the verified final scene from a generation case."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parent
HELPERS_DIR = ROOT / 'engine/source/scripts/internal/scene_generation'
RENDER_SCRIPT = HELPERS_DIR / 'real_assets/render_saved_scene.py'
RENDER_MODULE = ROOT / 'engine/source/scripts/internal/render/rhg_render_cinematic_v0_2_v10_49_asset_library_hdr_pbr.py'
EXPORT_PBR_SCRIPT = ROOT / 'export_pbr_scene.py'
OVRTX_SCRIPT = ROOT / 'ovrtx_render.py'
RENDERERS = ('blender', 'ovrtx')
GPU_BACKENDS = ('CUDA', 'OPTIX')
SMALL_FILE_BYTES = 1024 * 1024
RENDER_WRITTEN_FILES = {
    'camera_manifest.json', 'render_audit.json',
    'render_progress.json', 'render_timing.json',
}


class RenderCaseError(RuntimeError):
    """The case does not contain a renderable verified final scene."""


def _read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError, TypeError) as error:
        raise RenderCaseError(f'Cannot read JSON artifact {path}: {error}') from error


def _under(path, parent):
    path, parent = Path(path).resolve(), Path(parent).resolve()
    return path == parent or parent in path.parents


def _resolve_generated_manifest(case, result_path, value):
    if not isinstance(value, (str, os.PathLike)) or not str(value).strip():
        return None
    target = Path(value).expanduser()
    candidates = [target] if target.is_absolute() else [
        result_path.parent / target,
        case / target,
    ]
    for candidate in candidates:
        candidate = candidate.resolve()
        if not _under(candidate, case):
            continue
        if candidate.is_file():
            return candidate
        if candidate.is_dir():
            exact = candidate / 'composition_manifest.runtime.json'
            if exact.is_file():
                return exact
            nested = sorted(candidate.rglob('composition_manifest.runtime.json'))
            if len(nested) == 1:
                return nested[0]
    return None


def _select_manifest(case, final_output):
    result_paths = [final_output / 'chain' / 'result.json', final_output / 'result.json']
    rejected_result = False
    for result_path in result_paths:
        if not result_path.is_file():
            continue
        try:
            result = _read_json(result_path)
        except RenderCaseError:
            continue
        manifest = _resolve_generated_manifest(case, result_path, result.get('generated_manifest'))
        if manifest is None:
            continue
        geometry_passed = (result.get('full_geometry_passed') is True or
                           result.get('geometry_passed') is True)
        if (result.get('generation_executed') is False or not geometry_passed or
                result.get('output_contract_passed') is not True):
            rejected_result = True
            continue
        return manifest, 'chain_result'
    if rejected_result:
        raise RenderCaseError('Final chain result does not certify geometry and output contract')
    manifests = sorted(path for path in final_output.rglob('composition_manifest.runtime.json')
                       if 'original_template' not in path.parts)
    if len(manifests) != 1:
        raise RenderCaseError(f'Expected one final composition manifest, found {len(manifests)}')
    return manifests[0], 'unique_glob'


def _final_scene(case):
    """Return the verified generated scene and its manifest selection metadata."""
    case = Path(case).resolve()
    summary_path = case / 'execution_summary.json'
    if not summary_path.is_file():
        raise RenderCaseError(f'Missing execution summary: {summary_path}')
    summary = _read_json(summary_path)
    if summary.get('exit_code') != 0:
        raise RenderCaseError('Execution summary reports a nonzero exit_code')
    if summary.get('geometry_passed') is not True:
        raise RenderCaseError('Execution summary does not certify geometry_passed=true')
    if summary.get('output_contract_passed') is not True:
        raise RenderCaseError('Execution summary does not certify output_contract_passed=true')
    final_output = summary.get('final_output')
    if not final_output:
        raise RenderCaseError('Execution summary has no final_output')
    final_output = Path(final_output).expanduser()
    if not final_output.is_absolute():
        final_output = case / final_output
    final_output = final_output.resolve()
    if not _under(final_output, case) or not final_output.is_dir():
        raise RenderCaseError('Final output is missing or outside the case')
    manifest, selected_by = _select_manifest(case, final_output)
    scene_dir = manifest.parent
    blends = sorted(path for path in scene_dir.glob('*.blend')
                    if 'original_template' not in path.parts)
    if len(blends) != 1:
        raise RenderCaseError(f'Expected one final scene blend beside {manifest}, found {len(blends)}')
    return scene_dir, blends[0], summary, selected_by, manifest


def final_scene(case):
    """Return the verified generated scene selected by execution summary."""
    scene_dir, blend, summary, _, _ = _final_scene(case)
    return scene_dir, blend, summary


def _normalize_views(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = [] if not value.strip() else value.split(',')
    if not isinstance(value, (list, tuple)):
        raise RenderCaseError('Views must be a comma-separated string or a list of names')
    names = [str(item).strip() for item in value]
    if any(not name for name in names):
        raise RenderCaseError('Views must not contain empty names')
    return names


def _render_command(blender, scene, *, samples, width, height, device, gpu_backend,
                    profile, deadline_s, views=None):
    command = [str(blender), '--background', '--python', str(RENDER_SCRIPT), '--',
               '--scene', str(scene), '--helpers-dir', str(HELPERS_DIR),
               '--render-module', str(RENDER_MODULE), '--profile', profile,
               '--quality', 'publication', '--samples', str(samples),
               '--width', str(width), '--height', str(height),
               '--render-deadline-s', str(deadline_s), '--device', device]
    if gpu_backend:
        command.extend(['--gpu-backend', gpu_backend])
    if views is not None:
        command.extend(['--views', ','.join(_normalize_views(views))])
    return command


def _export_pbr_command(blender, blend, export_dir):
    return [str(blender), '--background', '--python-exit-code', '1',
            str(blend), '--python', str(EXPORT_PBR_SCRIPT), '--', '--binary-only', str(export_dir)]


def _ovrtx_command(ovrtx_python, export_dir, manifest, out_dir, *, samples, width, height,
                   ovrtx_gpu, ovrtx_mode, ovrtx_hdri=None, ovrtx_cache=None,
                   ovrtx_preset=None, ovrtx_randomize_seed=None,
                   ovrtx_randomize_split=None, ovrtx_wb_gains=None,
                   ovrtx_clutter=None, ovrtx_auto_clutter=False,
                   ovrtx_clutter_closeups=False, ovrtx_practical_lamps=False,
                   ovrtx_hdri_preset=None, ovrtx_dof_fstop=None,
                   ovrtx_auto_curtains=None, ovrtx_door_open_deg=None,
                   ovrtx_door_frames=None,
                   profile='presentation', views=None):
    command = [str(ovrtx_python), '-B', str(OVRTX_SCRIPT),
               '--export', str(export_dir), '--manifest', str(manifest),
               '--out', str(out_dir), '--gpu', str(ovrtx_gpu),
               '--mode', str(ovrtx_mode), '--spp', str(samples),
               '--width', str(width), '--height', str(height)]
    if ovrtx_preset:
        command.extend(['--preset', str(ovrtx_preset)])
    if profile == 'overview':
        command.append('--no-ceiling')
    if ovrtx_hdri:
        command.extend(['--hdri', str(Path(ovrtx_hdri).resolve())])
    if ovrtx_hdri_preset:
        command.extend(['--hdri-preset', str(ovrtx_hdri_preset)])
    if ovrtx_cache:
        command.extend(['--cache-root', str(Path(ovrtx_cache).resolve())])
    if ovrtx_randomize_seed is not None:
        command.extend(['--randomize-seed', str(int(ovrtx_randomize_seed))])
        if ovrtx_randomize_split:
            command.extend(['--randomize-split', str(ovrtx_randomize_split)])
    if ovrtx_wb_gains:
        command.extend(['--wb-gains', str(ovrtx_wb_gains)])
    if ovrtx_clutter:
        command.extend(['--clutter', str(Path(ovrtx_clutter).resolve())])
    if ovrtx_auto_clutter:
        command.append('--auto-clutter')
    if ovrtx_clutter_closeups:
        command.append('--clutter-closeups')
    if ovrtx_practical_lamps:
        command.append('--practical-lamps')
    if ovrtx_dof_fstop is not None:
        command.extend(['--dof-fstop', str(float(ovrtx_dof_fstop))])
    if ovrtx_auto_curtains is True:
        command.append('--auto-curtains')
    elif ovrtx_auto_curtains is False:
        command.append('--no-auto-curtains')
    if ovrtx_door_open_deg is not None:
        command.extend(['--door-open-deg', str(float(ovrtx_door_open_deg))])
    if ovrtx_door_frames is True:
        command.append('--door-frames')
    if views is not None:
        command.extend(['--views', ','.join(_normalize_views(views))])
    return command


def _camera_paths(manifest):
    paths = []
    for view in manifest.get('views', []) + manifest.get('cameras', []):
        if not isinstance(view, dict) or not view.get('path'):
            continue
        path = Path(view['path'])
        if path not in paths:
            paths.append(path)
    return paths


def _camera_view_names(manifest):
    names = []
    for view in manifest.get('views', []) + manifest.get('cameras', []):
        if not isinstance(view, dict) or not view.get('name'):
            continue
        name = str(view['name'])
        if name not in names:
            names.append(name)
    return names


def _resolve_gpu_backend(device, gpu_backend):
    if device != 'GPU':
        return None
    backend = gpu_backend or os.environ.get('RHG_GPU_BACKEND') or 'CUDA'
    if backend not in GPU_BACKENDS:
        choices = ', '.join(GPU_BACKENDS)
        raise RenderCaseError(f'Unsupported GPU backend {backend!r}; expected {choices}')
    return backend


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


@contextmanager
def _timed_phase(summary, name):
    started = time.monotonic()
    try:
        yield
    finally:
        summary[name] = time.monotonic() - started


def _copy_scene(scene_dir, copied_scene, blend, summary):
    linked, fallback = 0, 0

    def copy_file(source, destination):
        nonlocal linked, fallback
        source = Path(source)
        relative = source.relative_to(scene_dir)
        # Saved-scene rendering only reads blend/textures. JSON uses atomic
        # .tmp writes; final PNGs and publication exposure scouts are overwritten.
        writable = (source.name.removesuffix('.tmp') in RENDER_WRITTEN_FILES or
                    relative.parts[0] == 'exposure_scout' or
                    (len(relative.parts) == 1 and source.suffix.lower() == '.png' and
                     source.name.startswith(blend.stem + '_')))
        if not writable and source.stat().st_size >= SMALL_FILE_BYTES:
            try:
                os.link(source.resolve(), destination)
            except OSError:
                fallback += 1
            else:
                linked += 1
                return str(destination)
        return shutil.copy2(source, destination)

    try:
        shutil.copytree(scene_dir, copied_scene, copy_function=copy_file)
    finally:
        summary['copy_mode'] = ('mixed' if linked and fallback else
                                'hardlink' if linked else 'copy')


def render_case(case, *, samples=32, width=1280, height=720, device='GPU',
                gpu_backend=None, profile='presentation', deadline_s=900,
                output=None, blender=None, temp_root=None, views=None,
                renderer='blender', ovrtx_python=None, ovrtx_gpu=None,
                ovrtx_mode=None, ovrtx_hdri=None, ovrtx_cache=None,
                ovrtx_preset=None, ovrtx_randomize_seed=None,
                ovrtx_randomize_split=None, ovrtx_wb_gains=None,
                ovrtx_clutter=None, ovrtx_auto_clutter=False,
                ovrtx_clutter_closeups=False, ovrtx_practical_lamps=False,
                ovrtx_hdri_preset=None, ovrtx_dof_fstop=None,
                ovrtx_auto_curtains=None, ovrtx_door_open_deg=None,
                ovrtx_door_frames=None):
    """Render a verified case and return a process-style status code."""
    if renderer not in RENDERERS:
        choices = ', '.join(RENDERERS)
        raise RenderCaseError(f'Unsupported renderer {renderer!r}; expected {choices}')
    case = Path(case).resolve()
    default_subdir = 'ovrtx_' + profile if renderer == 'ovrtx' else profile
    output = (Path(output) if output is not None else case / 'renders' / default_subdir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    views = _normalize_views(views)
    params = {'renderer': renderer, 'samples': samples, 'width': width, 'height': height, 'device': device,
              'gpu_backend': gpu_backend, 'profile': profile, 'deadline_s': deadline_s,
              'views': views, 'blender': str(blender or os.environ.get('RHG_BLENDER') or '')}
    started = time.monotonic()
    summary = {'scene_path': None, 'blend_path': None, 'selected_by': None,
               'selected_manifest': None, 'execution_summary': None,
               'images': [], 'requested_views': views, 'views': [], 'actual_views': [],
               'view_fallbacks': {}, 'parameters': params,
               'copy_mode': 'copy', 'copy_s': 0.0, 'blender_s': 0.0, 'collect_s': 0.0,
               'elapsed_s': None, 'return_code': 1}
    try:
        actual_gpu_backend = _resolve_gpu_backend(device, gpu_backend) if renderer == 'blender' else None
        summary['parameters']['gpu_backend'] = actual_gpu_backend
        scene_dir, blend, execution_summary, selected_by, selected_manifest = _final_scene(case)
        summary.update(scene_path=str(scene_dir), blend_path=str(blend),
                       selected_by=selected_by, selected_manifest=str(selected_manifest),
                       execution_summary=execution_summary)
        blender = blender or os.environ.get('RHG_BLENDER')
        if not blender:
            raise RenderCaseError('Blender executable is required: pass --blender or set RHG_BLENDER')
        summary['parameters']['blender'] = str(blender)
        runtime_path = case / 'runtime.json'
        runtime = _read_json(runtime_path) if runtime_path.is_file() else {}
        environment = os.environ.copy()
        if not environment.get('RHG_LIBRARY_ROOT'):
            library_root = runtime.get('library_root')
            if library_root:
                environment['RHG_LIBRARY_ROOT'] = str(library_root)
            elif renderer == 'blender':
                raise RenderCaseError('RHG_LIBRARY_ROOT is unset and runtime.json has no library_root')
        with tempfile.TemporaryDirectory(prefix=f'.render_tmp_{os.getpid()}_',
                                          dir=str(temp_root if temp_root is not None else scene_dir.parent)) as folder:
            if renderer == 'ovrtx':
                actual_ovrtx_py = str(ovrtx_python or os.environ.get('RHG_OVRTX_PYTHON') or sys.executable)
                actual_ovrtx_gpu = str(ovrtx_gpu if ovrtx_gpu is not None else os.environ.get('RHG_OVRTX_GPU', '0'))
                actual_ovrtx_mode = str(ovrtx_mode or os.environ.get('RHG_OVRTX_MODE', 'PathTracing'))
                actual_ovrtx_hdri = ovrtx_hdri or os.environ.get('RHG_OVRTX_HDRI')
                actual_ovrtx_cache = ovrtx_cache or os.environ.get('RHG_OVRTX_CACHE')
                summary['parameters'].update(
                    ovrtx_python=actual_ovrtx_py, ovrtx_gpu=actual_ovrtx_gpu, ovrtx_mode=actual_ovrtx_mode,
                )
                export_dir = Path(folder) / 'pbr_export'
                result_dir = Path(folder) / 'ovrtx_out'
                summary['blend_sha256_before'] = _sha256(blend)
                with _timed_phase(summary, 'blender_s'):
                    try:
                        exp_cmd = _export_pbr_command(blender, blend, export_dir)
                        exp_done = subprocess.run(exp_cmd, check=False, env=environment, cwd=str(ROOT))
                        summary['blender_return_code'] = exp_done.returncode
                    finally:
                        summary['blend_sha256_after'] = _sha256(blend)
                        if summary['blend_sha256_after'] != summary['blend_sha256_before']:
                            raise RenderCaseError(f'Source blend changed during render: {blend}')
                if exp_done.returncode != 0:
                    summary['error'] = f'Blender PBR export exited with code {exp_done.returncode}'
                    return 1
                ovrtx_env = environment.copy()
                # OVRTX selects the GPU via active_cuda_gpus (--gpu); CUDA_VISIBLE_DEVICES can cause device mismatch.
                ovrtx_env.pop('CUDA_VISIBLE_DEVICES', None)
                actual_ovrtx_preset = ovrtx_preset or 'opt_pbr'
                ov_cmd = _ovrtx_command(
                    actual_ovrtx_py, export_dir, selected_manifest, result_dir,
                    samples=samples, width=width, height=height,
                    ovrtx_gpu=actual_ovrtx_gpu, ovrtx_mode=actual_ovrtx_mode,
                    ovrtx_hdri=actual_ovrtx_hdri, ovrtx_cache=actual_ovrtx_cache,
                    ovrtx_preset=ovrtx_preset, ovrtx_randomize_seed=ovrtx_randomize_seed,
                    ovrtx_randomize_split=ovrtx_randomize_split, ovrtx_wb_gains=ovrtx_wb_gains,
                    ovrtx_clutter=ovrtx_clutter, ovrtx_auto_clutter=ovrtx_auto_clutter,
                    ovrtx_clutter_closeups=ovrtx_clutter_closeups,
                    ovrtx_practical_lamps=ovrtx_practical_lamps,
                    ovrtx_hdri_preset=ovrtx_hdri_preset, ovrtx_dof_fstop=ovrtx_dof_fstop,
                    ovrtx_auto_curtains=ovrtx_auto_curtains,
                    ovrtx_door_open_deg=ovrtx_door_open_deg,
                    ovrtx_door_frames=ovrtx_door_frames,
                    profile=profile, views=views,
                )
                with _timed_phase(summary, 'ovrtx_s'):
                    ov_done = subprocess.run(ov_cmd, check=False, env=ovrtx_env, cwd=str(ROOT))
                    summary['ovrtx_return_code'] = ov_done.returncode
                if ov_done.returncode != 0:
                    summary['error'] = f'OVRTX renderer exited with code {ov_done.returncode}'
                    return 1
                copied_scene = result_dir
            else:
                copied_scene = Path(folder) / scene_dir.name
                with _timed_phase(summary, 'copy_s'):
                    summary['blend_sha256_before'] = _sha256(blend)
                    _copy_scene(scene_dir, copied_scene, blend, summary)
                command = _render_command(blender, copied_scene, samples=samples, width=width,
                                           height=height, device=device, gpu_backend=actual_gpu_backend,
                                           profile=profile, deadline_s=deadline_s, views=views)
                with _timed_phase(summary, 'blender_s'):
                    try:
                        completed = subprocess.run(command, check=False, env=environment, cwd=str(ROOT))
                        summary['blender_return_code'] = completed.returncode
                    finally:
                        # Check the source even if Blender fails before its own check.
                        summary['blend_sha256_after'] = _sha256(blend)
                        if summary['blend_sha256_after'] != summary['blend_sha256_before']:
                            raise RenderCaseError(f'Source blend changed during render: {blend}')
                if completed.returncode != 0:
                    summary['error'] = f'Blender exited with code {completed.returncode}'
                    return 1
            with _timed_phase(summary, 'collect_s'):
                audit_path = copied_scene / 'render_audit.json'
                camera_path = copied_scene / 'camera_manifest.json'
                if not audit_path.is_file() or not camera_path.is_file():
                    summary['error'] = 'Renderer produced no render audit or camera manifest'
                    return 1
                audit = _read_json(audit_path)
                camera_manifest = _read_json(camera_path)
                actual_views = camera_manifest.get('actual_views') or _camera_view_names(camera_manifest)
                summary['views'] = actual_views
                summary['actual_views'] = actual_views
                summary['view_fallbacks'] = camera_manifest.get('view_fallbacks', {})
                shutil.copy2(audit_path, output / 'render_audit.json')
                shutil.copy2(camera_path, output / 'camera_manifest.json')
                metrics_name = f'metrics_{ovrtx_preset or "opt_pbr"}.json'
                metrics_path = copied_scene / metrics_name
                if metrics_path.is_file():
                    shutil.copy2(metrics_path, output / metrics_name)
                if audit.get('passed') is not True:
                    summary['error'] = 'render_audit.json reports passed=false'
                    return 1
                images = []
                for listed in _camera_paths(camera_manifest):
                    source = listed if listed.is_absolute() else copied_scene / listed
                    if not source.is_file():
                        candidate = copied_scene / source.name
                        source = candidate if candidate.is_file() else source
                    if not source.is_file():
                        summary['error'] = f'Rendered image is missing: {listed}'
                        return 1
                    destination = output / source.name
                    shutil.copy2(source, destination)
                    images.append(str(destination))
                if not images:
                    summary['error'] = 'No rendered images were listed in camera_manifest.json'
                    return 1
                summary['images'] = images
                summary['return_code'] = 0
                return 0
    except RenderCaseError as error:
        summary['error'] = str(error)
        summary['return_code'] = 2
        raise
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        summary['error'] = str(error)
        return 1
    finally:
        summary['elapsed_s'] = time.monotonic() - started
        try:
            (output / 'render_summary.json').write_text(
                json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
        except OSError:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', type=Path, required=True)
    parser.add_argument('--renderer', choices=RENDERERS, default='blender')
    parser.add_argument('--samples', type=int, default=32)
    parser.add_argument('--width', type=int, default=1280)
    parser.add_argument('--height', type=int, default=720)
    parser.add_argument('--device', choices=('GPU', 'CPU'), default='GPU')
    parser.add_argument('--gpu-backend', choices=('CUDA', 'OPTIX'))
    parser.add_argument('--profile', choices=('presentation', 'overview'), default='presentation')
    parser.add_argument('--deadline-s', type=float, default=900)
    parser.add_argument('--views', help='Comma-separated view names to render in the requested order')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--blender')
    parser.add_argument('--ovrtx-python', help='Python interpreter with ovrtx and pxr installed (or RHG_OVRTX_PYTHON)')
    parser.add_argument('--ovrtx-gpu', help='Active CUDA GPU index for OVRTX (or RHG_OVRTX_GPU)')
    parser.add_argument('--ovrtx-mode', choices=('PathTracing', 'RealTimePathTracing'))
    parser.add_argument('--ovrtx-hdri', type=Path, help='Optional exterior latlong HDRI (.exr/.hdr) for OVRTX')
    parser.add_argument('--ovrtx-cache', type=Path, help='Persistent OVRTX shader/DDC cache directory')
    parser.add_argument('--ovrtx-preset', choices=('opt_pbr', 'opt_pbr_bright', 'opt_pbr_cinematic', 'baseline'), help='Optional OVRTX lighting/render preset')
    parser.add_argument('--ovrtx-randomize-seed', type=int, help='Optional deterministic appearance randomization seed for OVRTX')
    parser.add_argument('--ovrtx-randomize-split', choices=('train', 'test'), help='Disjoint train/test randomization split for OVRTX')
    parser.add_argument('--ovrtx-wb-gains', help='Optional comma-separated post-tonemap white-balance gains for OVRTX')
    parser.add_argument('--ovrtx-clutter', type=Path, help='Optional clutter_manifest.json for OVRTX procedural prop rendering')
    parser.add_argument('--ovrtx-auto-clutter', action='store_true', help='Auto-populate tabletops with procedural MDL household props in OVRTX')
    parser.add_argument('--ovrtx-clutter-closeups', action='store_true', help='Append hero tabletop close-up views for populated clutter in OVRTX')
    parser.add_argument('--ovrtx-practical-lamps', action='store_true', help='Enable warm 2750K practical lamp lights in OVRTX')
    parser.add_argument('--ovrtx-hdri-preset', help='Optional CC0 Poly Haven HDRI preset name for OVRTX')
    parser.add_argument('--ovrtx-dof-fstop', type=float, help='Optional shallow depth-of-field f-stop for OVRTX')
    parser.add_argument('--ovrtx-auto-curtains', action='store_true', default=None, help='Author procedural pleated curtains on windows in OVRTX')
    parser.add_argument('--ovrtx-no-auto-curtains', action='store_false', dest='ovrtx_auto_curtains', help='Disable procedural curtains in OVRTX')
    parser.add_argument('--ovrtx-door-open-deg', type=float, default=None, help='Repose hinged door leaves to ajar angle in degrees (e.g. 35) in OVRTX')
    parser.add_argument('--ovrtx-door-frames', action='store_true', default=None, help='Author wood-trim door frames in OVRTX')
    args = parser.parse_args(argv)
    try:
        return render_case(args.case, samples=args.samples, width=args.width, height=args.height,
                           device=args.device, gpu_backend=args.gpu_backend, profile=args.profile,
                           deadline_s=args.deadline_s, output=args.output, blender=args.blender,
                           views=args.views, renderer=args.renderer, ovrtx_python=args.ovrtx_python,
                           ovrtx_gpu=args.ovrtx_gpu, ovrtx_mode=args.ovrtx_mode,
                           ovrtx_hdri=args.ovrtx_hdri, ovrtx_cache=args.ovrtx_cache,
                           ovrtx_preset=args.ovrtx_preset, ovrtx_randomize_seed=args.ovrtx_randomize_seed,
                           ovrtx_randomize_split=args.ovrtx_randomize_split, ovrtx_wb_gains=args.ovrtx_wb_gains,
                           ovrtx_clutter=args.ovrtx_clutter, ovrtx_auto_clutter=args.ovrtx_auto_clutter,
                           ovrtx_clutter_closeups=args.ovrtx_clutter_closeups,
                           ovrtx_practical_lamps=args.ovrtx_practical_lamps,
                           ovrtx_hdri_preset=args.ovrtx_hdri_preset,
                           ovrtx_dof_fstop=args.ovrtx_dof_fstop,
                           ovrtx_auto_curtains=args.ovrtx_auto_curtains,
                           ovrtx_door_open_deg=args.ovrtx_door_open_deg,
                           ovrtx_door_frames=args.ovrtx_door_frames)
    except RenderCaseError as error:
        print(f'Render failed: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
