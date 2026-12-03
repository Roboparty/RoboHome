# Third-party components and data

## Python packages (installed by `scripts/setup_env.sh`, not stored in this repository)

| Package | Version | License | Installed into |
|---|---|---|---|
| numpy | 2.2.6 | BSD-3-Clause (wheel bundles OpenBLAS) | `src/engine/supervisor_site` |
| scipy | 1.15.3 | BSD-3-Clause (wheel bundles OpenBLAS) | `src/engine/supervisor_site` |
| Shapely | 2.1.2 | BSD-3-Clause (wheel bundles GEOS, LGPL-2.1) | `src/engine/supervisor_site` |
| Pillow | 12.3.0 | MIT-CMU | `src/engine/supervisor_site` |
| Rtree | 1.3.0 / 1.4.1 | MIT (wheel bundles libspatialindex) | `src/engine/supervisor_site`, `src/engine/runtime_site` |
| trimesh | 4.5.1 / 4.8.3 | MIT | `src/engine/supervisor_site`, `src/engine/runtime_site` |
| manifold3d | 3.5.4 | Apache-2.0 | all three sites |
| ispc_texcomp | 1.0.1 | MIT | `src/engine/inputs/native_site` |

## Project website font

- Inter is distributed under the [SIL Open Font License 1.1](project_page/assets/fonts/Inter-OFL.txt).

## Software not included

- **Blender 5.2.1 LTS** (GPL-2.0-or-later) — scripts that import `bpy` run inside a Blender installation configured with `RHG_BLENDER`.

## Data not included (each keeps its own terms)

- **RoboHome asset library and generated scenes:** not bundled with the source code. Licences are per asset, listed in `assets/catalog/items.csv` in the external catalog.

- **HSSD** (Habitat Synthetic Scenes Dataset) — CC BY-NC 4.0 (non-commercial). https://huggingface.co/datasets/hssd/hssd-hab
- **RPLAN** — research-only data-use agreement; redistribution in whole or in part is prohibited. Request access via https://ustc-gcl-f.github.io/projects/DeepLayout/index. Regression fixtures recorded on RPLAN-derived houses are not distributed either; the tests that replay them are skipped (see `fixtures/README.md`).

## Data included in this repository

- `src/assets/floors/*` — floor textures from ambientCG (CC0 1.0).
- `src/assets/window_scenery/*` — window-view backdrops derived from Poly Haven "green_point_park" (CC0 1.0), https://polyhaven.com/a/green_point_park
- `src/engine/source/configs/floorplans/demo_floorplans.json` — hand-authored demo floor plans by RoboHome, covered by the [project license](LICENSE).
- `examples/floorplan/synthetic_apartment.*` and matching regression fixtures — original synthetic drawing and simulated observations by RoboHome, covered by the [project license](LICENSE).
