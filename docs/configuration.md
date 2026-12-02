# Configuration

## Feature switches

The public `scene_workflow.py` launcher applies recommended defaults while preserving explicit environment settings. Set `RHG_LEGACY_DEFAULTS=1` to use the individual modules' fallback defaults instead.

| Variable | Read by | Public CLI default | Effect |
|---|---|---|---|
| `RHG_ENVELOPE_LAYOUT` | `src/task_scene_setup.py` | `1` | Requests semantic envelope layout before real asset search ([details](envelope-layout.md)); direct module fallback is off. |
| `RHG_WINDOW_RULES` | native plan generator | `1` | Set `0` for fixed window sizes ([details](window-rules.md)). |
| `RHG_ASSET_DIVERSITY` | `src/dynamic_selection.py` | `1` | Reorders candidates to avoid repeating an asset for the same role. |
| `RHG_INSTALLATION_CONTEXT_BLOCK` | `src/dynamic_selection.py` | `0` | Set `1` to block selection on unmet installation context. |
| `RHG_QUERY_TIMEOUT_S` | `src/dynamic_retrieval.py`, `src/asset_retrieval_audit.py` | 50 / 60 s | Retrieval query timeout. |
| `RHG_LAYOUT_RECOVERY_POLICY` | `src/layout_recovery.py` | `stable_group_v1` | Recovery candidate policy; direct module fallback is `conflict_weighted`. |

Child processes receive a selected environment. Options needed by the layout solver are also written into the request, for example `search.envelope_layout`. Set them before running `scene_workflow.py prepare`.

## External inputs

The repository README describes the runtime and asset environment variables, including `RHG_BLENDER`, `RHG_ROOTFS`, `RHG_LIBRARY_ROOT` and `RHG_RUNTIME_TEMPLATE`. Supply external datasets and runtime dependencies separately. Keep local configuration outside the checkout.

Optional floorplan seed manifests are read only from `RHG_FLOORPLAN_SEED_ROOT` when it is configured. The default floorplan library contains the bundled hand-authored demos.

The optional image generation client requires both `IMAGE2_BASE_URL` and `IMAGE2_API_KEY`. `IMAGE2_MODEL` selects the model. Supply credentials through the environment; keep them outside version control.

`src/prepare_supplemental_materials.py` requires `--config` or `RHG_MATERIAL_CONFIG` pointing to a JSON object containing `runtime_template`, `mdl_sdk_root` and `mdl_sdk_python`. A relative `runtime_template` is resolved beside that JSON file; its `mdl_search_paths` array supplies the SDK's material search directories. Paths may use the explicit `${NAME}` environment syntax.

Asset curation scripts use the following variables (`tools/asset_curation/site.example.env` provides relative examples). A missing required location stops the script with the variable name.

| Variable | Meaning |
|---|---|
| `RHG_WORK_ROOT` | Working root for retrieval, audit and release directories. |
| `RHG_CURATION_WORK` | Curation run outputs. |
| `RHG_ASSET_AUDIT`, `RHG_ASSET_AUDIT_SCRIPTS` | Asset audit outputs and helper scripts. |
| `RHG_RETRIEVAL_DIR` | Retrieval SQLite files. |
| `RHG_HSSD_ROOT` | HSSD asset library root. |
| `RHG_PARENT_RELEASE` | Parent `attribute_releases.json`. |
| `RHG_USD_SITE` | Optional directory containing `usd-core`. |

## Optional OVRTX PathTracing renderer

`scene_workflow.py render --case "$CASE" --renderer ovrtx` exports full PBR channels (`src/export_pbr_scene.py`, architectural textures up to 2048 px and furniture up to 1024 px) from the verified `.blend` scene and renders closed-ceiling OmniPBR/OmniGlass interior views via `src/ovrtx_render.py` (with albedo-adaptive physical exposure, ACES Filmic tonemapping, and OptiX denoising). Requires an NVIDIA RT-Core GPU and an environment with `ovrtx`, `pxr`, `numpy`, and `Pillow`.

| Variable | Meaning |
|---|---|
| `RHG_OVRTX_PYTHON` | Python executable with `ovrtx` and `pxr` installed (defaults to current interpreter). |
| `RHG_OVRTX_GPU` | Active CUDA GPU index passed to `active_cuda_gpus` (default `0`; avoid setting `CUDA_VISIBLE_DEVICES`). |
| `RHG_OVRTX_MODE` | OVRTX render mode (`PathTracing` or `RealTimePathTracing`; default `PathTracing`). |
| `RHG_OVRTX_HDRI` | Optional exterior latlong `.exr` / `.hdr` sky map. |
| `RHG_OVRTX_CACHE` | Persistent OVRTX shader/DDC cache directory for warm startup across runs. |
| `RHG_VISUAL_ASSET_CACHE` | Optional local cache directory for pinned CC0 Poly Haven HDRIs and 2K PBR sets (`src/visual_assets.py`). |

### Procedural household assets & cinematic MDL rendering

`src/procedural_assets.py` (or `scene_workflow.py generate-asset --category <cat> --out <dir>`) generates watertight multi-part household assets (`mug`, `cup`, `wine_glass`, `bottle`, `bowl`, `plate`, `apple`, `book`, `notebook`, `tissue_box`, `remote`, `pen_holder`, `napkin`, `kitchen_towel`) with procedural PBR textures and custom MDL 1.7 shaders (`src/assets/mdl/RoboHomeDielectric.mdl`, `RoboHomeFabric.mdl`, `RoboHomeCeramic.mdl`). Pass `--ovrtx-preset opt_pbr_cinematic --ovrtx-auto-clutter` to `render_case.py` (or `--preset opt_pbr_cinematic --auto-clutter --clutter-closeups` directly to `src/ovrtx_render.py`) to populate validated tabletops with diverse procedural props, enable 2750 K practical lamp accents, and sanitize low-poly beveled flat normals for clean PathTracing contact shadows.

To relocate paths in your own data, set `RHG_OLD_DATA_ROOT` to the original absolute prefix and create rewritten copies:

```sh
python3 tools/relocate_paths.py --map "${RHG_OLD_DATA_ROOT:?set the original absolute data prefix}=../datasets" --out ../relocated-data ../local-inputs
python3 tools/relocate_paths.py --map "${RHG_OLD_DATA_ROOT:?set the original absolute data prefix}=../datasets" --check ../relocated-data
```

The tool replaces complete path components, preserves JSON validity and leaves its inputs unchanged.
