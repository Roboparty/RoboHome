# RoboHome

Official implementation for **[RoboHome: Whole-Home Simulation Scene and Data Generation for Embodied Long-Horizon Loco-Manipulation](https://arxiv.org/abs/2611.37700)**
by Haifeng Zhang<sup>†</sup>, Yuchen Wang<sup>‡</sup>, Yuchen Bian<sup>‡</sup>, Ningze Qi<sup>‡</sup>, Shengze Xu<sup>‡</sup>, Qizhao Geng<sup>‡</sup>, Haoyang Luo, Hanbing Zhang, Qimai Yan, Zhexiong Wang, Zengxiang Huang, Rui Song, Jianjie Chen, Guangxin Yang, Junhan Sun, and Qiaozhi Wang<sup>&ast;</sup>.

<sup>†</sup> Project Leader · <sup>‡</sup> Core contributors · <sup>&ast;</sup> Corresponding author: [wangqiaozhi@roboparty.com](mailto:wangqiaozhi@roboparty.com)

[![Open the project page](https://img.shields.io/badge/Project_Page-RoboHome-276749?logo=githubpages&logoColor=white)](https://roboparty.github.io/RoboHome/)
[![Paper on arXiv](https://img.shields.io/badge/arXiv-2611.37700-B31B1B?logo=arxiv&logoColor=white)](https://arxiv.org/abs/2611.37700)
[![GitHub repository](https://img.shields.io/badge/GitHub-RoboHome-181717?logo=github&logoColor=white)](https://github.com/Roboparty/RoboHome)
![Hugging Face: Coming soon](https://img.shields.io/badge/Hugging_Face-Coming_soon-FFD21E?logo=huggingface&logoColor=white)

## About

RoboHome turns real residential floor plans into furnished simulation environments. It places furniture at its original size, checks which rooms a robot can reach from the entrance, and leaves enough space to open doors and drawers.

In these homes, RoboHome generates robot trajectories without human demonstrations. For example, a robot picks up a box from the hallway floor, carries it through a bedroom doorway, and sets it on a low table. Task programs use motion references from generated videos, and the simulator replays the trajectories to check that the robot can complete them.

![Generated homes and furniture on the left, a furnished home in the center, and robot task sequences on the right.](project_page/media/paper/teaser.webp)

*Figure 1. RoboHome generates both the homes and the trajectories shown here. The right panel shows the Unitree G1, RoboParty RP1, and wheeled dual-arm Luna interacting with household objects.*

## Code

The [scene generation code](src/) is available under the [Apache License 2.0](LICENSE). Start with the [installation and usage guide](USAGE.md) to configure the runtime and generate a scene with the [command-line launcher](scene_workflow.py). See the [examples](examples/) and [configuration reference](docs/configuration.md) for inputs and settings.

External datasets, asset libraries, and simulator runtimes are not included. See the [third-party notices](THIRD_PARTY_NOTICES.md) for their terms.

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
