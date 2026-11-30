"""Render native human-eye views, prioritizing the living-room task views.

Uses every original native camera and the original rendering/evidence checks;
only the work schedule changes so the user can inspect the task room first.
"""
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'engine'))
from real_test import render_wholehouse as native


def main():
    original = native.camera_schedule

    def task_first(plan, diagnostic_overviews=False):
        rows = original(plan, diagnostic_overviews)
        return sorted(rows, key=lambda row: (
            not row[1]['required'], 'living' not in row[1].get('room_ids', []), row[0]))

    native.camera_schedule = task_first
    status = native.main()
    if status == 0:
        args = native.parse_args()
        before = native.snapshot(args.scene)
        detail = dict(schema='rhg.optional-detail-status.v1', passed=False,
                      scope='supplemental_image_only', native_status=status)
        try:
            from render_living_detail import render_detail
            render_detail(native, args)
            detail['passed'] = True
        except Exception as error:
            detail.update(error_type=type(error).__name__, error=str(error))
        detail['source_unchanged'] = native.snapshot(args.scene) == before
        if not detail['source_unchanged']:
            detail['passed'] = False
            status = 1
        native.save(args.output.with_name(args.output.name + '_detail_status.json'), detail)
        print(json.dumps(detail), flush=True)
    return status


if __name__ == '__main__':
    raise SystemExit(main())
