# RoboHome

Official implementation for **[RoboHome: Whole-Home Simulation Scene and Data Generation for Embodied Long-Horizon Loco-Manipulation](https://arxiv.org/abs/2611.37700)**
by Haifeng Zhang<sup>†</sup>, Yuchen Wang<sup>‡</sup>, Yuchen Bian<sup>‡</sup>, Ningze Qi<sup>‡</sup>, Shengze Xu<sup>‡</sup>, Qizhao Geng<sup>‡</sup>, Haoyang Luo, Hanbing Zhang, Qimai Yan, Zhexiong Wang, Zengxiang Huang, Rui Song, Jianjie Chen, Guangxin Yang, Junhan Sun, and Qiaozhi Wang<sup>&ast;</sup>.

<sup>†</sup> Project Leader · <sup>‡</sup> Core contributors · <sup>&ast;</sup> Corresponding author: [wangqiaozhi@roboparty.com](mailto:wangqiaozhi@roboparty.com)

[![Open the project page](https://img.shields.io/badge/Project_Page-RoboHome-276749?logo=githubpages&logoColor=white)](https://roboparty.github.io/RoboHome/)
[![Paper on arXiv](https://img.shields.io/badge/arXiv-2611.37700-B31B1B?logo=arxiv&logoColor=white)](https://arxiv.org/abs/2611.37700)
[![GitHub repository](https://img.shields.io/badge/GitHub-RoboHome-181717?logo=github&logoColor=white)](https://github.com/Roboparty/RoboHome)
![Hugging Face: Coming soon](https://img.shields.io/badge/Hugging_Face-Coming_soon-FFD21E?logo=huggingface&logoColor=white)
[![License: RoboHome Noncommercial](https://img.shields.io/badge/License-RoboHome_Noncommercial-356C82)](LICENSE)

## News

- 💬 **December 2, 2026:** We started a [RoboHome WeChat group](#wechat-group) to discuss scene and motion generation. Scan the QR code to join.
- ⭐ **December 2, 2026:** RoboHome reached **100 GitHub stars** the day after the code release. Thank you for the support!
- 🚀 **December 1, 2026:** We released the [RoboHome scene generation code](#code) and its [installation and usage guide](USAGE.md).

## About

RoboHome turns real residential floor plans into furnished simulation environments. It places furniture at its original size, checks which rooms a robot can reach from the entrance, and leaves enough space to open doors and drawers.

In these homes, RoboHome generates robot trajectories without human demonstrations. For example, a robot picks up a box from the hallway floor, carries it through a bedroom doorway, and sets it on a low table. Task programs use motion references from generated videos, and the simulator replays the trajectories to check that the robot can complete them.

![Generated homes and furniture on the left, a furnished home in the center, and robot task sequences on the right.](project_page/media/paper/teaser.webp)

*Figure 1. RoboHome generates both the homes and the trajectories shown here. The right panel shows the Unitree G1, RoboParty RP1, and wheeled dual-arm Luna interacting with household objects.*

## Code

This release contains the [scene generation pipeline](src/). Its [command-line launcher](scene_workflow.py) builds the walls and rooms from a floor plan, selects and places furniture, and produces a Blender scene with geometry and accessibility checks. The workflow saves robot task specifications alongside each scene; it does not execute the robot tasks shown in Figure 1.

### Project structure

```text
scene_workflow.py    Command-line entry point
src/                 Scene generation, layout, rendering, and audit code
  engine/            Native engine and configuration
  assets/            Bundled floor textures and window backdrops
  input/             External index configuration
scripts/             Environment setup
requirements/        Pinned Python dependencies
examples/            Example inputs
tools/               Batch collection, floor-plan preparation, and asset curation
tests/               Regression tests and synthetic fixtures
paper_eval/          Evaluation scripts used in the paper
docs/                Technical documentation
project_page/        Project website and media
```

### Install and configure

The target platform is Ubuntu 22.04 (x86-64), with Python 3.10 for the supervisor and Python 3.11 inside the native runtime. Layout search runs on the CPU; rendering uses Blender 5.2.1 LTS and an NVIDIA GPU.

```sh
git clone https://github.com/Roboparty/RoboHome.git
cd RoboHome
python3.10 scene_workflow.py --help
```

### External data and configuration

The repository includes five hand-authored demonstration floor plans, floor textures, and window backdrops, but not the furniture library or generated scene dataset. Cloning the code is enough to inspect the CLI; generating a furnished home also requires Blender, the native runtime, and the asset inputs below. RPLAN data is not bundled or needed for the demonstration plans.

| Environment variable | What to provide |
| --- | --- |
| `RHG_BLENDER` | Path to the Blender executable |
| `RHG_ROOTFS` | Native root filesystem containing `usr/bin/python3.11` |
| `RHG_LIBRARY_ROOT` | Asset library directory containing `models/` and `registry/` |
| `RHG_RUNTIME_TEMPLATE` | Runtime JSON with `blender`, `library_root`, and `annotation_index` |
| `RHG_PREPARED_ASSET_POOL` | Prepared asset SQLite database and its matching `.receipt.json` alongside it |
| `RHG_COLLISION_FRAME_MAPPINGS` | Collision-frame mappings JSON |
| `RHG_RPLAN_SEEDS` | Optional external floor-plan library; leave unset to use the bundled plans |
| `RHG_FLOORPLAN_VLM_MODEL` | Local Qwen3-VL model directory; needed only for image input |

Set these paths to existing local files and directories; the [usage guide](USAGE.md#external-data-and-configuration) includes an example. Then install the pinned packages from the repository root:

```sh
scripts/setup_env.sh python3.10 "$RHG_ROOTFS/usr/bin/python3.11"
```

For image input, also install the [floor-plan dependencies](requirements-floorplan.txt).

### Generate a scene

With the runtime and assets configured, this example uses a bundled plan for a two-bedroom home with a kitchen, living room, and balcony. Use a fresh case directory for each run.

```sh
unset RHG_RPLAN_SEEDS
CASE="$PWD/src/engine/runs/text-two-bedrooms"
python3.10 scene_workflow.py build-shell --case "$CASE" --description "A home with 2 bedrooms, a kitchen, a living room, and a balcony"
python3.10 scene_workflow.py prepare --case "$CASE"
python3.10 scene_workflow.py execute --case "$CASE"
python3.10 scene_workflow.py audit --case "$CASE"
python3.10 scene_workflow.py render --case "$CASE"
```

Open `$CASE/execution_summary.json` and check `exit_code`, `final_output`, and the audit warnings. A successful generation run is not evidence that a robot completed a task. For image input, optional OVRTX path tracing, or stricter audit checks, see the [usage guide](USAGE.md#generate-a-scene) and [configuration reference](docs/configuration.md).

### Tools and documentation

| Task | Where to start |
| --- | --- |
| Try an input or bring your own floor plans | [Examples](examples/) and [external floor-plan libraries](tools/rplan_library/README.md) |
| Understand how furniture is placed and rooms stay accessible | [Envelope layout](docs/envelope-layout.md), [window rules](docs/window-rules.md), and [passability](docs/passability.md) |
| Generate scenes in batches or prepare assets | [Collection tools](tools/collection/README.md) and [asset curation](tools/asset_curation/README.md) |
| Evaluate scenes or test a code change | [Evaluation scripts](paper_eval/README.md), [regression tests](tests/), and [development checks](USAGE.md#development-checks) |

## License

You can use, modify, and share RoboHome code free of charge for noncommercial purposes, including teaching and noncommercial research. When sharing the code, include the license and notices and identify modified files. See the [RoboHome Noncommercial License 1.0](LICENSE).

**Commercial use requires prior written permission from RoboParty.** This includes internal R&D, evaluation, scene or training-data generation, and model training for a commercial product or service. To request permission, describe your organization and intended use in an email to [wangqiaozhi@roboparty.com](mailto:wangqiaozhi@roboparty.com).

Third-party assets and datasets keep their own terms. See the [third-party notices](THIRD_PARTY_NOTICES.md). Material previously released under Apache 2.0 remains available under that license. See the [last Apache-licensed revision](https://github.com/Roboparty/RoboHome/blob/efcdac134940671bcfcd8675af619d88aa3fbc87/LICENSE).

## WeChat Group

Scan the QR code in WeChat to join the RoboHome Scene and Motion Generation group. Please use this invitation before December 9, 2026.

<img src="docs/community/wechat-group.png" alt="QR code for the RoboHome Scene and Motion Generation WeChat group" width="280">

## Citation

If you find this work useful, please cite:

```bibtex
@misc{zhang2026robohomewholehomesimulationscene,
      title={RoboHome: Whole-Home Simulation Scene and Data Generation for Embodied Long-Horizon Loco-Manipulation},
      author={Haifeng Zhang and Yuchen Wang and Yuchen Bian and Ningze Qi and Shengze Xu and Qizhao Geng and Haoyang Luo and Hanbing Zhang and Qimai Yan and Zhexiong Wang and Zengxiang Huang and Rui Song and Jianjie Chen and Guangxin Yang and Junhan Sun and Qiaozhi Wang},
      year={2026},
      eprint={2611.37700},
      archivePrefix={arXiv},
      primaryClass={cs.RO},
      url={https://arxiv.org/abs/2611.37700},
}
```
