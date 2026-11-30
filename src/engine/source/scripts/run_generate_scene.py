#!/usr/bin/env python3
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = repo_root()
    internal_dir = root / "scripts" / "internal" / "scene_generation"
    if '--manual-diagnostic' not in args:
        sys.path.insert(0, str(internal_dir / 'real_assets'))
        from asset_bundle_runtime import enter_bundle
        enter_bundle(args, __file__)
        from stable_pipeline import main as stable_main
        return stable_main(args)
    args.remove('--manual-diagnostic')
    target = internal_dir / "run_rhg_v16_21p_manual_acceptance_preview.py"
    if not target.exists():
        print(f"missing scene generation entrypoint: {target}", file=sys.stderr)
        return 2

    env = os.environ.copy()
    env["PYTHONPATH"] = str(internal_dir) + os.pathsep + env.get("PYTHONPATH", "")
    command = [sys.executable, str(target), *args]
    print("Running scene generation:")
    print(" ".join(command))
    return subprocess.run(command, cwd=str(internal_dir), env=env).returncode


if __name__ == "__main__":
    raise SystemExit(main())
