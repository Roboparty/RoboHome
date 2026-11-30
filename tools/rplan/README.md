# Floorplan utility compatibility commands

The maintained RPLAN conversion, screening and door-attachment workflow is documented in [rplan_library](../rplan_library/README.md). Obtain RPLAN separately under its license and set `RPLAN_MAT` to your local `data.mat`. Converted plans are local outputs and are not bundled with this repository.

`build_full.sh` and `build_conventional.sh` forward to the maintained builders. The remaining scripts support existing local workflows: `draw_plans.py` draws libraries, `pick_trials.py` selects one plan per kind, `filter_library.py` filters shell-check results, and `collect_results.py` summarizes saved external-driver trial results. Use each script's `--help` for its inputs.

To build actual Blender shells from a converted library, configure the external runtime as described in the repository README:

```sh
export RHG_ROOTFS=../runtime/rootfs
export RHG_BLENDER=../runtime/blender/blender
python3 tools/rplan/shell_check.py --tree "$PWD" \
  --library ../floorplan-libraries/t100.json --count 10 --workers 1 \
  --out ../floorplan-libraries/shell-check.json
```

Successful shell checks remove their cases from `src/engine/runs`; failed cases remain for inspection. `--keep` retains successful cases too. An external driver can be selected explicitly with `RHG_RPLAN_DRIVER_DIR`; the public launcher is used by default.

For sequential generation trials, set `RHG_TRIAL_HOME` to the output directory and use the same runtime environment variables as the public launcher:

```sh
export RHG_TRIAL_HOME=../floorplan-trials
bash tools/rplan/run_trials.sh ../floorplan-libraries/trials trial three_bedrooms
```

Each named JSON library is passed through `RHG_RPLAN_SEEDS`. The runner executes `build-shell`, `prepare` and `execute`, saving stage logs beneath `RHG_TRIAL_HOME/validation`. Cases are created under the selected checkout’s `src/engine/runs/trial_<prefix>_<kind>` directory. `RHG_TRIAL_SNAPSHOT` optionally selects another checkout and `RHG_PYTHON` selects its Python interpreter. Existing external drivers remain supported through an explicit `RHG_TRIAL_DRIVER`; `RHG_WORKSPACE_ROOT` is a compatibility alias for the output root.
