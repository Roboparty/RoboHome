# Three Fresh Whole-House Cases

Run from the RoboHomeGen project root:

```bash
python3 -B engine/real_test/run_three_houses.py --help
python3 -B engine/real_test/run_three_houses.py prepare --help
python3 -B engine/real_test/run_three_houses.py execute --help
python3 -B engine/real_test/run_three_houses.py render --help
```

The driver fixes the seeds to **2026102401, 2026102402, 2026102403**. Each case
generates one new procedural layout/shell, then projects its complete fresh entity
inventory into a generation-only request using verified prepared asset domains.
Native semantic keys, procedural kinds, room IDs, functional relationships and
preferred poses come from that case's shell. Asset dimensions remain native-owned.
Historical furnished scenes and projected requests are never used as new scenes.

## Prerequisites

The parent stages inputs and launches commands. This driver does not connect to
the server or choose a free GPU automatically. Required staged dependencies are:

- `source/` and its procedural generator, floorplan corpus and native verifiers.
- `inputs/runtime_template.json` with valid external asset, annotation, prepared-pool,
  support/geometry and MDL paths. Prepared SQLite pools require their native
  `.receipt.json` sidecars; those hashes and parent-pool relationships are checked.
- `inputs/native_site/`, `runtime_site/`, and `supervisor_site/`, copied with the
  existing fusion staging procedure. They must support the supervisor imports.
- Compatible receipts/catalogues in `inputs/material_cache/`; the native adapter
  validates implementation and catalogue hashes before copying to an attempt's
  isolated structural-material cache. An incompatible cache is not trusted.
- Native generation Python and Blender configured for your environment.
- Python with Linux `/proc`, `os.pidfd_open` and
  `signal.pidfd_send_signal`. Both the driver and preparation supervisor worker use
  the configured supervisor interpreter. The native generator uses the
  separately configured generation interpreter.

Before **execute**, the parent must finish and freeze coordinator changes, then
verify the derivative's `BASE_SHA256SUMS` source identity. That inventory covers
the unchanged source tree (1,322 files), so coordinator edits alone do not require
resealing. Coordinators are bound dynamically by execution input hashes.
Preparation is independent of coordinator hashes and can run while those changes
settle. Do not reseal or edit source/coordinators during execution.

## Prepare on CPU

Choose a new output directory. Failed directories remain immutable evidence.
`three_cases_01` was the parent-reported failed supervisor attempt; preserve it.

```bash
python3 -B engine/real_test/run_three_houses.py prepare \
  --output runs/three_cases_02
```

Preparation is sequential: four CPU threads, empty CUDA visibility, no rendering,
one shell-generation command per seed, 1,800 seconds for the shell command and
2,400 seconds for its complete supervisor worker. It has no seed retries. Override
the worker bound with `--timeout-s`; `--generation-python` selects another native
venv executable without resolving its symlink. The runtime template supplies the
Blender path. Every case has its own baseline, runtime, usage ledger, caches,
temporary directories and Blender configuration. Shared input asset pools remain
read-only and hash-bound. No historical usage ledger is imported.

`three_cases.json` is updated after each case. `prepared.json` binds the shell,
request, semantic audit, runtime/config and prepared pools. A failure in one case
does not skip the other fixed seeds. An interrupted/failed preparation is preserved;
retry the same three seeds only in a newly named root, never relabel old outputs.

## Execute and Repair

```bash
python3 -B engine/real_test/run_three_houses.py execute \
  --prepared runs/three_cases_02
python3 -B engine/real_test/run_three_houses.py execute \
  --prepared runs/three_cases_02 --execute
```

The first command prints a plan; the second launches. `--case 2026102401` selects a
single prepared case; repeat `--case` for a subset. Different cases may be launched
independently by the parent. Do not launch a second process for the same case.
Existing phase outputs are refused. Each case has an 8,000-second outer bound
(`--timeout-s`), a 7,200-second repair deadline and at most **two total attempts**.
These are same-seed local repairs of the same house, not layout/seed resampling.
Only the controller's verified repairable diagnostics can authorize attempt two;
unknown geometry, missing evidence and native contract failures remain blockers.

Execution writes a fresh `execution_config.json` with the bounded repair policy,
leaving all preparation-bound files untouched. This also supports cases prepared
before the repair policy was added to the driver. The copied fusion native adapter
retains its guards and native commands:

1. `run_mainline_pipeline.py --stop-after assemble`, expecting exit **75**.
2. Blender `verify_saved_blend.py`, expecting exit **0** and a passing readback.
3. Blender `verify_scene_geometry.py`, expecting exit **0** and a passing receipt.

The wrapper changes only the adapter's environment factory to use case-local
cache/config/temp paths. Native stage bounds remain 1,800 / 420 / 420 seconds;
its enclosing generation command is bounded at 2,700 seconds. Strict saved geometry
measurement is enabled with a 900-second bound. All are supervised through the
existing process-control contract, including its documented observed-descendant
containment limits. Native thread flags remain the adapter's existing 12 threads.

## Render Even When Geometry Is Pending

```bash
python3 -B engine/real_test/run_three_houses.py render \
  --prepared runs/three_cases_02
python3 -B engine/real_test/run_three_houses.py render \
  --prepared runs/three_cases_02 --execute \
  --gpu-uuid GPU-01234567-89ab-cdef-0123-456789abcdef
```

Replace the example UUID with the parent's selected available GPU's full UUID.
Omit `--gpu-uuid` for CPU rendering. Rendering uses 640x360, eight samples, a
360-second renderer budget and a 720-second outer bound per saved scene. The GPU
choice is scoped through CUDA visibility. Cases/attempts render sequentially in
one invocation; use `--case` for parent-controlled scheduling.

This separate phase discovers only furnished scenes under the current case's
`execution/chain/attempt_*` or `execution/chain/round_*/attempt_*` directories.
It excludes preparation shells and never searches historical outputs. A saved blend
can be rendered even when strict geometry or the native adapter's later verifier
fails. Without a saved blend, the phase reports that no scene can be rendered.
It records original manifest/blend hashes and validates produced image/depth file
hashes. Partial images, failed receipts and logs remain available on timeout.

## Evidence and Exit Codes

Per case, inspect `prepare.log`, `layout.log`, their independent `.receipt.json`
files, `request_semantic_audit.json`, and `prepared.json`. Generation/repair logs
live under `execution/chain/`; `execute.log` has the outer supervisor output.
`case_diagnostics.json` and `execute_result.json` summarize saved scene hashes,
room/entity counts, strict geometry status, and paths/hashes for native/geometry
and repair reports. `diagnostic_render/scene_*/` contains RGB/depth/index evidence,
with independent `render_*.log` and receipts beside it. `render_result.json` and
`diagnostic_render/result.json` summarize diagnostic rendering separately.

Execute intentionally defers rendering; therefore missing visibility evidence can
produce exit 1 even when generation and strict geometry succeed. Inspect the status
and receipts, then run render. Render exit 0 means its saved scenes rendered with
unchanged sources and bound output files; visibility coverage can still fail.
Neither diagnostic rendering nor its exit status upgrades strict geometry,
whole-house acceptance, native dynamics, robot success or training eligibility.
`physical_qualified` and `whole_task_acceptance` always remain false. Combining
these diagnostic renders into final acceptance is a separate controller review.

Focused local tests (run from the directory containing the derivative package):

```bash
python3 -B -m unittest wholehouse_generation_20261024_closedloop.tests.test_three_case_runner
```

These tests use local fixtures and short local subprocesses. They do not establish
server dependency readiness or claim that the three real cases have completed.
