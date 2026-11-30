#!/usr/bin/env python3
"""Keep the plans of a library whose Blender shell built (the report or the .jsonl progress file of shell_check.py).
  filter_library.py --library lib.json --report hall_all.jsonl --out lib_verified.json
Plans the report does not mention are dropped too, so a run that was stopped early gives a smaller, still verified library."""
import argparse
import json
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--library', required=True, type=Path)
    ap.add_argument('--report', required=True, type=Path)
    ap.add_argument('--out', required=True, type=Path)
    args = ap.parse_args()
    text = args.report.read_text()
    if args.report.suffix == '.jsonl':
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        rows = json.loads(text)['rows']
    built = {row['plan_id'] for row in rows if row['passed']}
    library = json.loads(args.library.read_text())
    kept = [plan for plan in library['plans'] if plan['plan_id'] in built]
    library.update(plan_count=len(kept), plans=kept,
                   shell_check=dict(report=str(args.report), checked=len(rows), built=len(built), library_plan_count_before=len(library['plans'])))
    args.out.write_text(json.dumps(library, ensure_ascii=False))
    print('%d of %d plans kept (%d checked, %d built)' % (len(kept), library['shell_check']['library_plan_count_before'], len(rows), len(built)))


if __name__ == '__main__':
    main()
