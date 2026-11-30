#!/usr/bin/env python3
"""Run every unittest module in two source trees and compare results.

Usage: run_regression.py <modified_tree> <baseline_tree> <test_python> <out_dir>

Each module runs in its own process (cwd = the test file's directory),
with a per-module timeout and GPUs hidden. Results are written as JSON.
"""
import concurrent.futures as cf
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

TIMEOUT_S = 180
WORKERS = 8
GROUP_GLOBS = [
    ('top', '.', 'test_*.py'),
    ('project_tests', 'tests', 'test_*.py'),
    ('engine_root', 'engine', 'test_*.py'),
    ('engine_tests', 'engine/tests', 'test_*.py'),
    ('real_assets_tests',
     'engine/source/scripts/internal/scene_generation/real_assets/tests', 'test_*.py'),
]
RA = 'engine/source/scripts/internal/scene_generation/real_assets'


def discover(tree):
    tree = Path(tree)
    source = tree / 'src' if (tree / 'src').is_dir() else tree
    found = []
    for group, rel, pattern in GROUP_GLOBS:
        base = source if rel.startswith('engine') else tree
        for path in sorted((base / rel).glob(pattern)):
            if path.is_file():
                found.append((group, str(path.relative_to(tree))))
    return found


SITES = []  # tree-relative dependency dirs prepended to PYTHONPATH (e.g. engine/supervisor_site)


def run_one(tree, rel, python):
    tree = Path(tree)
    source = tree / 'src' if (tree / 'src').is_dir() else tree
    path = tree / rel
    env = dict(os.environ)
    env['CUDA_VISIBLE_DEVICES'] = ''
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['PYTHONPATH'] = os.pathsep.join([*(str(tree / p) for p in SITES),
        *(str(source / p) for p in ('.', 'engine', 'engine/tests', RA, RA + '/tests'))])
    start = time.time()
    try:
        proc = subprocess.run([python, '-B', '-m', 'unittest', path.stem],
                              cwd=path.parent, env=env, capture_output=True,
                              text=True, timeout=TIMEOUT_S)
        out = proc.stdout + proc.stderr
        code = proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        out = ((exc.stdout or b'').decode(errors='replace') if isinstance(exc.stdout, bytes) else (exc.stdout or '')) + \
              ((exc.stderr or b'').decode(errors='replace') if isinstance(exc.stderr, bytes) else (exc.stderr or ''))
        code = None
        timed_out = True
    ran = re.findall(r'^Ran (\d+) tests?', out, re.M)
    status = 'timeout' if timed_out else ('ok' if code == 0 else 'failed')
    failing = sorted(set(re.findall(r'^(?:FAIL|ERROR): (\S+ \([^)]*\))', out, re.M)))
    import_error = bool(re.search(r'ImportError|ModuleNotFoundError', out)) and not ran
    return dict(module=rel, status=status, returncode=code,
                ran=int(ran[-1]) if ran else 0, failing=failing,
                import_error=import_error, seconds=round(time.time() - start, 1),
                tail=out[-3000:] if status != 'ok' else '')


def run_tree(tree, modules, python):
    results = {}
    with cf.ThreadPoolExecutor(WORKERS) as pool:
        futures = {pool.submit(run_one, tree, rel, python): rel for _, rel in modules}
        for future in cf.as_completed(futures):
            results[futures[future]] = future.result()
    return results


def main():
    modified, baseline, python, out_dir = map(Path, sys.argv[1:5])
    if len(sys.argv) > 5 and sys.argv[5]:
        SITES.extend(sys.argv[5].split(','))
    out_dir.mkdir(parents=True, exist_ok=True)
    modules = discover(modified)
    report = dict(modified=str(modified), baseline=str(baseline), python=str(python), sites=SITES,
                  timeout_s=TIMEOUT_S, module_count=len(modules), started=time.time())
    for name, tree in (('modified', modified), ('baseline', baseline)):
        report[name] = run_tree(tree, modules, str(python))
        (out_dir / 'regression_report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False))
    report['finished'] = time.time()
    # Comparison
    diff = []
    for _, rel in modules:
        m, b = report['modified'][rel], report['baseline'].get(rel)
        if b is None:
            continue
        new_fail = sorted(set(m['failing']) - set(b['failing']))
        fixed = sorted(set(b['failing']) - set(m['failing']))
        if m['status'] != b['status'] or new_fail or fixed or m['ran'] != b['ran']:
            diff.append(dict(module=rel, modified_status=m['status'], baseline_status=b['status'],
                             modified_ran=m['ran'], baseline_ran=b['ran'],
                             newly_failing=new_fail, newly_passing=fixed))
    report['differences'] = diff
    (out_dir / 'regression_report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False))
    (out_dir / 'DONE').write_text('done\n')


if __name__ == '__main__':
    main()
