"""Re-audit saved validation runs and write final_table.json.

Set RHG_VALIDATION_ROOT to the directory containing w_*, x_* and z_* runs.
For each seed the z_ > x_ > w_ preference selects one finished run.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    configured = os.environ.get('RHG_VALIDATION_ROOT')
    if not configured:
        raise SystemExit('Set RHG_VALIDATION_ROOT to the directory containing validation runs.')
    root = Path(configured).expanduser().resolve()
    if not root.is_dir():
        raise SystemExit('RHG_VALIDATION_ROOT must name an existing directory.')
    audit = Path(__file__).resolve().parents[2] / 'src/layout_conventions_audit.py'
    preference = {'z': 3, 'x': 2, 'w': 1}
    best = {}
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or not directory.name.startswith(('w_', 'x_', 'z_')):
            continue
        result_file = directory / 'results.json'
        if not result_file.is_file():
            continue
        results = json.loads(result_file.read_text())
        if not results:
            continue
        result = results[0] if isinstance(results, list) else results
        priority = preference[directory.name[0]]
        if result['seed'] not in best or priority > best[result['seed']][0]:
            best[result['seed']] = (priority, directory, result)
    rows = []
    for seed, (_, directory, result) in sorted(best.items(), key=lambda item: int(item[0])):
        row = dict(seed=seed, run=directory.name, status=result['status'],
                   driver_status=result['status'], elapsed_s=result['elapsed_s'])
        conventions = directory / 'run_01/layout_conventions.json'
        if conventions.is_file():
            manifest = Path(json.loads(conventions.read_text())['manifest'])
            shell = manifest.parent / 'shell_geometry_input.json'
            with tempfile.TemporaryDirectory(prefix='rhg_validation_') as temporary:
                output = Path(temporary) / 'audit.json'
                command = [sys.executable, '-B', str(audit), '--manifest', str(manifest), '--out', str(output)]
                if shell.is_file():
                    command += ['--shell', str(shell)]
                completed = subprocess.run(command, check=False, stdout=subprocess.DEVNULL)
                if completed.returncode not in (0, 2):
                    raise subprocess.CalledProcessError(completed.returncode, command)
                report = json.loads(output.read_text())
            row.update(fails=report['fail_count'], warns=report['warn_count'],
                fail_rules=[f['rule'] for f in report['findings'] if f['severity'] == 'fail'],
                warn_rules=sorted({f['rule'] for f in report['findings'] if f['severity'] == 'warn'}))
            if row['status'] in ('accepted_with_conventions', 'visibility_passed_conventions_failed'):
                row['status'] = 'accepted_with_conventions' if report['passed'] else 'visibility_passed_conventions_failed'
        rows.append(row)
    (root / 'final_table.json').write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    for row in rows:
        print(row['seed'], row['run'], row['status'], row['elapsed_s'], row.get('fails'), row.get('warns'), row.get('fail_rules', ''))


if __name__ == '__main__':
    main()
