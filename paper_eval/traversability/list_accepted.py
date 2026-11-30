"""List accepted saved scenes from RHG_VALIDATION_ROOT/final_table.json."""
import json
import os
from pathlib import Path


def main():
    configured = os.environ.get('RHG_VALIDATION_ROOT')
    if not configured:
        raise SystemExit('Set RHG_VALIDATION_ROOT to the directory containing final_table.json.')
    root = Path(configured).expanduser().resolve()
    rows = json.loads((root / 'final_table.json').read_text())
    rows = rows.get('rows', rows) if isinstance(rows, dict) else rows
    output = []
    for row in rows:
        if row['status'] != 'accepted_with_conventions':
            continue
        results = json.loads((root / row['run'] / 'results.json').read_text())
        result = results[0] if isinstance(results, list) else results
        case = Path(result['case'])
        blends = sorted(case.rglob('fullhome_asset_v16_000.blend'), key=lambda path: path.stat().st_mtime)
        output.append(dict(seed=row['seed'], run=row['run'], case=str(case),
            result_keys=sorted(result)[:20], blends=[str(path) for path in blends]))
    target = Path(os.environ.get('RHG_ACCEPTED_SCENES_OUTPUT', 'accepted_scenes.json'))
    target.write_text(json.dumps(output, indent=1))
    for row in output:
        print(row['seed'], row['run'], len(row['blends']))
    if output:
        print('result keys:', output[0]['result_keys'])


if __name__ == '__main__':
    main()
