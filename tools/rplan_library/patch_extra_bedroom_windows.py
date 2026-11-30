#!/usr/bin/env python3
"""Give further bedrooms (bedroom_3, bedroom_4 ... typed *_bedroom) exterior windows, like master and guest.

The generator's window step (`add_exterior_windows`) only looked at the room ids master, guest, living, kitchen, balcony, dining and bath, so
a third bedroom of a converted RPLAN flat never got a window. The patch adds `bedroom_window_ids_v1(plan)` (master, guest, then the further
bedrooms in id order) and uses it where the code tested `rid in {"master", "guest"}`. A plan with two bedrooms behaves exactly as before.

  patch_extra_bedroom_windows.py <path to rhg_task_contract_generate_v16_1p_procedural_pure.py> [--apply]
Every replacement has to match exactly once; without --apply nothing is written. The original is kept as <file>.bak_rplanwin."""
import shutil
import sys
from pathlib import Path

HELPER = '''def bedroom_window_ids_v1(plan: dict[str, Any]) -> list[str]:
    """Rooms that follow the bedroom window rules: master, guest and every further bedroom of the plan (bedroom_3 ... of a type that
    contains "bedroom", the id and type task_scene_setup.residential_plan gives a third bedroom)."""
    further = sorted(
        str(r.get("room_id")) for r in plan.get("rooms", [])
        if str(r.get("room_id")).startswith("bedroom_") and "bedroom" in str(r.get("room_type", ""))
    )
    return ["master", "guest", *further]


def bedroom_window_preferred_sides_v16_21p('''

EDITS = [
    ('def bedroom_window_preferred_sides_v16_21p(', HELPER),
    ('    for rid in ("master", "guest"):\n        preferred_sides = bedroom_window_preferred_sides_v16_21p(plan, rid)',
     '    for rid in bedroom_window_ids_v1(plan):\n        preferred_sides = bedroom_window_preferred_sides_v16_21p(plan, rid)'),
    ('sides = bedroom_window_preferred_sides_v16_21p(plan, rid) if rid in {"master", "guest"} else preferred_sides.get(rid, ["N", "S", "E", "W"])',
     'sides = bedroom_window_preferred_sides_v16_21p(plan, rid) if rid in bedroom_window_ids_v1(plan) else preferred_sides.get(rid, ["N", "S", "E", "W"])'),
    ('    target_order = ["master", "guest", "living", "kitchen", "balcony", "dining"] + (["bath"] if WINDOW_RULES_ENABLED else [])',
     '    bedroom_ids = set(bedroom_window_ids_v1(plan))\n'
     '    target_order = [*bedroom_window_ids_v1(plan), "living", "kitchen", "balcony", "dining"] + (["bath"] if WINDOW_RULES_ENABLED else [])'),
    ('        if rid in {"master", "guest"}:\n            side_order = bedroom_window_preferred_sides_v16_21p(plan, rid)',
     '        if rid in bedroom_ids:\n            side_order = bedroom_window_preferred_sides_v16_21p(plan, rid)'),
    ('            elif rid in {"master", "guest"}:\n                width = float(BEDROOM_WINDOW_WIDTH_M)',
     '            elif rid in bedroom_ids:\n                width = float(BEDROOM_WINDOW_WIDTH_M)'),
    ('if WINDOW_RULES_ENABLED and rid in {"master", "guest"} and width > float(BEDROOM_WINDOW_WIDTH_M) + 1e-6:',
     'if WINDOW_RULES_ENABLED and rid in bedroom_ids and width > float(BEDROOM_WINDOW_WIDTH_M) + 1e-6:'),
    ('allow_shrink=balcony_open_width is None and rid not in {"master", "guest"},',
     'allow_shrink=balcony_open_width is None and rid not in bedroom_ids,'),
]


def main(argv):
    path = Path(argv[1])
    text = path.read_text(encoding='utf-8')
    for old, new in EDITS:
        count = text.count(old)
        if count != 1:
            raise SystemExit('ABORT: expected exactly 1 occurrence, found %d of: %s' % (count, old.strip().splitlines()[0][:100]))
        text = text.replace(old, new)
    if '--apply' not in argv:
        print('dry run: all %d replacements match' % len(EDITS))
        return 0
    backup = path.with_name(path.name + '.bak_rplanwin')
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(text, encoding='utf-8')
    print('patched %s (%d replacements), original kept as %s' % (path, len(EDITS), backup.name))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
