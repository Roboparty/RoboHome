# Test fixtures

`adaptive_serialized_entities.json` is a serialized furniture request used by `tests/test_adaptive_room_relations.py`.

## Replay fixtures that are not distributed

Several regression tests replay houses generated on RPLAN-derived floor plans. RPLAN data may not be redistributed, so these recorded houses are not part of this repository:

| Fixture | Used by |
| --- | --- |
| `fixtures/n1_scene_001_window_source.json` | `tests/test_authored_window_diagnostics.py` |
| `fixtures/r7_residential_search.json.gz` | `tests/test_residential_group_search.py` (r7 replay cases) |
| `fixtures/r8_opening_plan.json` | `tests/test_adaptive_shell.py` |
| `src/passability_fixture.json` | `tests/test_passability.py` (recorded apartment cases) |
| `src/plan_fixture_house_b.json`, `src/plan_fixture_house_d.json` | `tests/test_window_generation.py` |
| `tests/fixtures/current_home_floor_plan.json` | `tests/test_hallway_open_revision.py` |
| `tests/fixtures/kitchen_completion_scene.json` | `tests/test_kitchen_completion_layout.py` (recorded kitchen cases) |
| `tests/fixtures/marked_decoration_parent.json` | `tests/test_marked_decoration.py` |
| `src/engine/tests/fixtures/door_furnished_v2_3_regression.json` | `src/engine/tests/test_door_probe_final_geometry.py` |

The tests that need them are skipped when the files are absent. The synthetic cases in the same test files still run.
