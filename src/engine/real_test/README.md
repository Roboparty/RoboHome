# Real Full-House Smoke Test

This operational driver runs a fresh layout, derives a complete generation-only
request from existing verified role domains, executes the new frontier chain,
and exports collision meshes from the actual saved Blender scene. No seed
resampling, geometry fallback, native robot execution or acceptance relaxation
is added by this driver. The existing candidate solver retains its normal
declared candidate budget; this is not a whole-scene retry.

## External Environment

This is an integration driver, not a self-contained smoke test. Configure
`RHG_EVAL_ROOT`, `RHG_REAL_HOUSE_TEMPLATE`, `RHG_ROLE_HELPER`,
`RHG_PROJECT_HELPER`, `RHG_BLENDER`, and `RHG_RPLAN_SEEDS` for your installation.
The template, helper scripts, floorplan seeds, asset library, Blender, Python
environment, and any native SDK/runtime are external inputs.

## Actual Invocation

```sh
python3 -B engine/real_test/run_real_house.py \
  --generation-python "$RHG_GENERATION_PYTHON" \
  --output engine/runs/real-house-smoke-01
```

This output directory must not be reused. The script creates it exclusively.
Seed 2026101805 and indexed-quality floorplan index 4 come from the existing
house05 template and are declared before launch. There is no random seed search.

`real_house_result.json` records the actual final outcome. Stage logs, command
receipts, historical input hashes, request derivation and the frontier-chain
audit/output review are retained next to it. A successful generation result
still leaves `physical_qualified` and `whole_task_acceptance` false.
