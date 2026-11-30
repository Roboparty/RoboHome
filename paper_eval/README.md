# Paper evaluation utilities

These optional scripts analyze saved scenes and produce evaluation inputs. The generation workflow does not import them. Use a Python environment with NumPy, Shapely, PyYAML and Pillow where required. Blender scripts run with the configured Blender executable, for example `"$RHG_BLENDER" -b ../cases/example/scene.blend --python paper_eval/traversability/dump_walls.py -- <arguments>`.

| Directory | Purpose |
|---|---|
| `validation/` | Re-run conventions audits on saved validation results and write `final_table.json`. |
| `envelope/` | Re-layout saved manifests with semantic envelopes and prepare VLM audit jobs. |
| `traversability/` | List accepted scenes, extract wall sections and inspect approximate floorplan reachability. |
| `object_records/` | Build object records, render object masks, infer visual properties and demonstrate decisions. |

Set `RHG_VALIDATION_ROOT=../validation-runs` for `validation/collect_validation.py` and `traversability/list_accepted.py`. The former reads completed `w_*`, `x_*` and `z_*` runs, preferring `z_` over `x_` over `w_` for each seed. The latter writes `accepted_scenes.json` in the working directory; `RHG_ACCEPTED_SCENES_OUTPUT` can select a different output file. Other scripts accept explicit command-line paths or read files from their working directory; check each script before running it.

`object_records/perceive.py` uses an OpenAI-compatible interface configured through `OPENAI_API_KEY` and `OPENAI_BASE_URL`. Keep credentials in your environment.

The provisional physics tables contain placeholder mass, friction, load and heat values, so they cannot support empirical evaluation. `decide.py` uses the same tables for its records and decision rules, which creates circular agreement; it is a demonstration. Object support coordinates assume a centered asset origin. VLM results remain inferred evidence.

The generation workflow's passability check is `src/passability.py` and `rule_passability`, followed by checks on saved geometry. The separate traversability prototype approximates furniture by rectangles and walls by one height section and omits door leaves; report those limitations with any results derived from it.
