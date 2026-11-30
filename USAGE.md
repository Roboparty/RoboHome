# RoboHome installation and usage

This guide covers the scene generation workflow. For the paper, project page and citation, see the [project README](README.md).

## Project structure

```text
scene_workflow.py       public command-line launcher
src/                    generation, selection, layout, rendering and audit modules
  engine/               native generation engine, configurations and geometry helpers
  assets/               bundled floor textures and window backdrops
  input/                external index configuration
scripts/                environment setup
requirements/           pinned runtime dependencies
tools/                  collection, floor-plan and asset preparation tools
tests/                  regression tests and synthetic fixtures
examples/               example inputs
docs/                   configuration and method documentation
```

Implementation modules and their small JSON resources stay together because native workers copy and import them as siblings. Use the root launcher from any working directory; use `src/` as the source root when a lower-level tool accepts a source-tree argument. External datasets are configured separately. Generated case directories belong under `src/engine/runs/` and are ignored by Git.

## Requirements

| Component | Configuration |
| --- | --- |
| Linux | Ubuntu 22.04 x86_64 is the target generation environment |
| Supervisor Python | CPython 3.10 |
| Native runtime Python | CPython 3.11 in the configured root filesystem |
| Blender | 5.2.1 LTS, configured with `RHG_BLENDER` |
| GPU | NVIDIA CUDA rendering; layout search runs on CPU |

Install the pinned packages with the interpreters for each environment:

```sh
scripts/setup_env.sh python3.10 "$RHG_ROOTFS/usr/bin/python3.11"
```

The script installs packages into `src/engine/supervisor_site`, `src/engine/runtime_site` and `src/engine/inputs/native_site`. Blender uses its bundled Python. Image-based floor-plan input additionally requires PyTorch, Transformers with Qwen3-VL support, and the packages in `requirements-floorplan.txt`.

## External data and configuration

The external asset catalog and scene data are separate from this source release. Once the dataset is public, use the following commands to download the subsets you need:

```sh
python3 -m pip install huggingface_hub
hf download RoboParty/RoboHome --repo-type dataset --local-dir external/robohome --include 'assets/catalog/**' 'scenes/manifests/**'
hf download RoboParty/RoboHome --repo-type dataset --local-dir external/robohome --include 'assets/archives/public/**'
```

Pin `--revision` for reproducibility. Join split archives in filename order and verify their SHA256 manifest before extraction. Per-asset licenses are recorded in the dataset catalog; generated scenes inherit the terms of their constituent assets.

Set the data locations for your installation. These examples use directories you create; they do not download the native runtime or asset metadata:

```sh
export RHG_BLENDER="$(command -v blender)"
export RHG_ROOTFS="$PWD/external/rootfs"
export RHG_LIBRARY_ROOT="$PWD/external/asset-library"
export RHG_RUNTIME_TEMPLATE="$PWD/external/runtime-template.json"
export RHG_PREPARED_ASSET_POOL="$PWD/external/prepared-assets.sqlite3"
export RHG_COLLISION_FRAME_MAPPINGS="$PWD/external/collision-frame-mappings.json"
```

| Variable | Required input |
| --- | --- |
| `RHG_BLENDER` | Blender executable |
| `RHG_ROOTFS` | Native runtime root filesystem |
| `RHG_LIBRARY_ROOT` | Asset library containing `models/` and `registry/` |
| `RHG_RUNTIME_TEMPLATE` | JSON with `blender`, `library_root` and `annotation_index` |
| `RHG_PREPARED_ASSET_POOL` | Prepared asset SQLite file and its valid sibling `.receipt.json` |
| `RHG_COLLISION_FRAME_MAPPINGS` | Collision-frame mapping JSON |
| `RHG_RPLAN_SEEDS` | Optional external floor-plan library; defaults to the bundled demonstration library |
| `RHG_FLOORPLAN_VLM_MODEL` | Local Qwen3-VL model directory, for image input |

External paths must be explicitly configured. JSON resources can use `${RHG_NAME}` variables; missing variables produce a configuration error. The optional scene editing resources also require their asset and evidence directories, described in [configuration](docs/configuration.md). Source and evidence hashes are checked after path expansion.

## Generate a scene

The repository includes five hand-authored demonstration floor plans with one or two bedrooms, independent of third-party floor-plan data. For a two-bedroom scene:

```sh
unset RHG_RPLAN_SEEDS
CASE="$PWD/src/engine/runs/text-two-bedrooms"
python3 scene_workflow.py build-shell --case "$CASE" --description "两室住宅，需要厨房、客厅和阳台"
python3 scene_workflow.py prepare --case "$CASE"
python3 scene_workflow.py execute --case "$CASE"
python3 scene_workflow.py audit --case "$CASE"
python3 scene_workflow.py render --case "$CASE"
# Optional whole-home OVRTX PathTracing backend (requires RT-Core GPU + ovrtx/pxr):
python3 scene_workflow.py render --case "$CASE" --renderer ovrtx --samples 64
```

Use a fresh case directory beneath `src/engine/runs/` for each generation. Add `--seed` to `build-shell` for reproducible floor-plan selection. A room-count request without a matching floor plan fails explicitly. Robot task specifications are saved as sidecars; scene generation does not execute robot tasks.

For image input, configure a local model and supply your own floor-plan image:

```sh
export RHG_FLOORPLAN_VLM_MODEL="$PWD/external/Qwen3-VL-model"
python3 -m pip install -r requirements-floorplan.txt
CASE="$PWD/src/engine/runs/image-floorplan"
python3 scene_workflow.py build-shell --case "$CASE" --floorplan-image external/floorplan.png
python3 scene_workflow.py prepare --case "$CASE"
python3 scene_workflow.py execute --case "$CASE"
python3 scene_workflow.py audit --case "$CASE"
```

Run image input with the interpreter that provides OpenCV, PyTorch and Transformers. Unreliable scale evidence stops generation and saves a draft for review; `--floorplan-scale-m-per-pixel` supplies an explicit scale. Door connectivity and structural topology are checked before shell generation.

## Check results

Read `<case>/execution_summary.json` for `exit_code`, `attempt_count`, `final_output`, `status`, geometry validation and audit warnings. A successful default `execute` requires saved geometry validation, the output contract and unchanged inputs. Missing whole-house rendering evidence is reported as a warning and does not certify visual acceptance, physics or robot task success.

Set `RHG_STRICT_WHOLEHOUSE_AUDIT=1` to require complete whole-house audit evidence. Geometry failures, invalid output contracts and changed inputs remain failures in either mode. Recovery attempts retain their original results; the summary points to the final attempt.

The workflow applies its recommended selection, recovery, envelope-layout and rendering defaults without overwriting explicitly configured environment variables. See [configuration](docs/configuration.md), [envelope layout](docs/envelope-layout.md), [window rules](docs/window-rules.md) and [passability](docs/passability.md).

Additional saved-scene operations are available through `complete-kitchen`, `revise-connections`, `place-dining`, `decorate-scene` and `revise-home`. Each command documents its inputs with `--help`; these operations require their corresponding source and evidence configuration.

## Larger floor-plan libraries

RPLAN data is not distributed in this repository. Obtain access from the [RPLAN authors](https://ustc-gcl-f.github.io/projects/DeepLayout/index), comply with its data-use terms, and build an external library with [tools/rplan_library](tools/rplan_library/README.md). Set `RHG_RPLAN_SEEDS` to the resulting JSON. The demonstration library is suitable for exercising the workflow, not for claiming population coverage or production-scale validation.

## Batch collection and asset tools

[Collection tools](tools/collection/README.md) manage CPU/GPU slots, case directories, logs, retries and audit rendering through the public launcher. [Asset curation tools](tools/asset_curation/README.md) use explicitly configured external data roots. [Evaluation scripts](paper_eval/README.md) consume generated evidence without promoting it to physical or task qualification.

## Development checks

With the geometry and test dependencies installed:

```sh
python3 -m pip install -r requirements/supervisor.txt pytest PyYAML
python3 -m pytest tests -q
python3 tools/release/check_public_release.py
python3 tools/release/check_source_integrity.py
```

The release check flags potential publication issues in text, configurations and compressed fixtures. When run on the entire public repository, it also inspects the project website and may flag public correspondence or third-party attribution; review those findings separately from the source snapshot. Source integrity checks the current published engine bytes; it is independent of scene qualification. Blender, external model weights, asset archives, native root filesystems and simulator execution remain separate runtime requirements.

Regression tests that replay houses recorded on RPLAN-derived floor plans are skipped, because those fixtures are not distributed; see [fixtures](fixtures/README.md).
