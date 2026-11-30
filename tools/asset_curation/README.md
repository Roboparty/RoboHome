# Asset curation tools

These optional tools create and inspect asset attribute releases and retrieval indexes. External assets, audit outputs and release artifacts are supplied separately. Configure their locations in `site.example.env` before running a script; `curation_paths.py` reports the required variable when one is missing. Source consumers are loaded from `src/engine/source/scripts/internal/scene_generation/real_assets`.

```sh
cp tools/asset_curation/site.example.env ../curation.env
# Edit ../curation.env for your datasets and output directories.
. ../curation.env
python3 tools/asset_curation/verify_pose.py
```

The scripts operate on versioned files beneath the configured directories. Inspect each script's input and output names before choosing a release. Retrieval indexes containing corrected poses must be paired with attribute releases describing the same transforms; preparation cross-checks their identities.

To opt into a curated release, pass its index and release explicitly:

```sh
python3 scene_workflow.py prepare --case src/engine/runs/example \
  --retrieval-index "$RHG_RETRIEVAL_DIR/full_matrix_reviewed_compatibility_v7.sqlite3" \
  --appearance-index "$RHG_RETRIEVAL_DIR/full_matrix_reviewed_compatibility_v7.sqlite3" \
  --attribute-release "$RHG_CURATION_WORK/release_final/attribute_releases.json"
```

Articulation and VLM front estimates are inferred evidence. They do not constitute human review or certified geometry. Pose corrections address tilt; in-plane yaw and support, usage-space or shape metadata may require separate validation. Validate a new index/release pair on saved scenes before using its results in evaluation.
