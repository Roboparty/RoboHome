#!/usr/bin/env python3
"""Unified command-line entrypoint for the native scene workflow."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
SHELL_BUILDER = ROOT / 'build_native_shell_case.py'
TASK_PIPELINE = ROOT / 'task_scene_pipeline.py'
RENDER_CASE = ROOT / 'render_case.py'


def configure_oss_defaults() -> None:
    """Apply CLI recommendations without replacing explicit caller settings.

    Window scenery is enabled by ``prepare`` in the persisted runtime rather
    than by injecting an additional environment default here.
    """
    if os.environ.get('RHG_LEGACY_DEFAULTS') == '1':
        return
    defaults = {
        'RHG_ROOM_SEARCH_BUDGETS': '{"bath":{"max_nodes_per_room":20000}}',
        'RHG_FLOOR_COVER_COLLISION_OMISSION': '1',
        'RHG_RECOVERY_MAX_ATTEMPTS': '20',
        'RHG_PENETRATION_TOLERANCE_M': '0.001',
        'RHG_COMPACT_KITCHEN': '1',
        'RHG_ENVELOPE_LAYOUT': '1',
        'RHG_LAYOUT_RULES': 'proposed',
        'RHG_DOOR_LEAF_FALLBACK_POLICY': 'open_internal_v1',
        'RHG_RECOVERY_SEARCH_BUDGET_POLICY': 'shared_recovery_budget_v1',
        'RHG_LAYOUT_RECOVERY_POLICY': 'stable_group_v1',
        'RHG_SUPPORT_COLLISION_OMISSION_POLICY': 'decorative_lamp_v1',
        'RHG_EARLY_OMISSION_MIN_ATTEMPTS': '2',
        'RHG_RECOVERY_SOLVE_CAP_S': '240',
    }
    for name, value in defaults.items():
        os.environ.setdefault(name, value)
    cache_home = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache')
    os.environ.setdefault(
        'RHG_DIGEST_CACHE', str(cache_home / 'robohomegen/digest'))
    # The optional cache validates filesystem locality before lazily creating
    # its directory. CLI defaults must not touch an inherited network path.


def main() -> int:
    configure_oss_defaults()
    parser = argparse.ArgumentParser(
        description='Build a shell, prepare and generate a scene, or audit an execution.')
    parser.add_argument(
        '--door-policy',
        choices=('strict', 'open_internal_v1'),
        default=None,
        help='Override RHG_DOOR_LEAF_FALLBACK_POLICY (use strict to keep all interior doors instead of omitting collided leaves)',
    )
    subparsers = parser.add_subparsers(dest='stage', required=True)
    subparsers.add_parser('build-shell', help='Build a fresh native structural shell', add_help=False)
    subparsers.add_parser('prepare', help='Prepare task and asset selection against a shell', add_help=False)
    subparsers.add_parser('execute', help='Generate and automatically audit the scene', add_help=False)
    subparsers.add_parser('render', help='Render a verified generated scene', add_help=False)
    subparsers.add_parser('audit', help='Audit an existing execution', add_help=False)
    subparsers.add_parser('complete-kitchen', help='Complete and verify a saved kitchen with reviewed real assets', add_help=False)
    subparsers.add_parser('revise-connections', help='Revise this saved house: open living/dining and move bathroom entrance to hallway', add_help=False)
    subparsers.add_parser('place-dining', help='Rotate the reviewed dining group and place its west end against the wall', add_help=False)
    subparsers.add_parser('decorate-scene', help='Add marked plants, tile wet-area floors and use wood on the marked wardrobe doors', add_help=False)
    subparsers.add_parser('revise-home', help='Apply the reviewed room, glazing, lighting and structural surface corrections', add_help=False)
    subparsers.add_parser('export-sim', help='Export unified OpenUSD (UsdPhysics) + multi-part colliders + articulation + MuJoCo MJCF', add_help=False)
    subparsers.add_parser('populate-clutter', help='Populate detected horizontal support surfaces with collision-free manipulable objects', add_help=False)
    subparsers.add_parser('generate-asset', help='Generate a standalone procedural household 3D asset (.usdc/.obj + custom MDL shaders)', add_help=False)
    subparsers.add_parser('simulate', help='Run Gym-Anything-aligned multiphysics simulation (Newton 1.5 rigid/cloth/softbody/MPM/DFSPH fluid or MuJoCo flexcomp)', add_help=False)
    args, forwarded = parser.parse_known_args()
    if args.door_policy:
        os.environ['RHG_DOOR_LEAF_FALLBACK_POLICY'] = args.door_policy

    if args.stage == 'build-shell':
        command = [str(SHELL_BUILDER), '--execute', *forwarded]
    elif args.stage == 'render':
        command = [str(RENDER_CASE), *forwarded]
    elif args.stage == 'complete-kitchen':
        command = [str(ROOT / 'run_kitchen_completion.py'), *forwarded]
    elif args.stage == 'revise-connections':
        command = [str(ROOT / 'run_connection_revision.py'), *forwarded]
    elif args.stage == 'place-dining':
        command = [str(ROOT / 'run_dining_wall_revision.py'), *forwarded]
    elif args.stage == 'revise-home':
        command = [str(ROOT / 'run_home_revision.py'), *forwarded]
    elif args.stage == 'decorate-scene':
        command = [str(ROOT / 'run_marked_decoration.py'), *forwarded]
    elif args.stage == 'export-sim':
        command = [str(ROOT / 'export_sim_usd.py'), *forwarded]
    elif args.stage == 'populate-clutter':
        command = [str(ROOT / 'populate_clutter.py'), *forwarded]
    elif args.stage == 'generate-asset':
        command = [str(ROOT / 'procedural_assets.py'), *forwarded]
    elif args.stage == 'simulate':
        command = [str(ROOT / 'multiphysics_sim.py'), *forwarded]
    else:
        command = [str(TASK_PIPELINE), args.stage, *forwarded]
    environment = os.environ.copy()
    if args.stage == 'build-shell' and '--floorplan-image' in forwarded:
        conda_lib = Path(sys.prefix) / 'lib'
        if conda_lib.is_dir():
            existing = environment.get('LD_LIBRARY_PATH', '')
            paths = [part for part in existing.split(os.pathsep) if part]
            if str(conda_lib) not in paths:
                environment['LD_LIBRARY_PATH'] = os.pathsep.join([str(conda_lib), *paths])
    return subprocess.run(
        [sys.executable, '-B', *command], check=False, env=environment
    ).returncode


if __name__ == '__main__':
    raise SystemExit(main())
