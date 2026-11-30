"""Build one bounded experiment configuration without shared write paths."""
import os
from pathlib import Path


def isolated_configuration(template, root, delivery, repo, scene_seed, task_seed):
    root, delivery, repo = (Path(p).resolve() for p in (root, delivery, repo))
    if root == delivery or not root.is_relative_to(delivery):
        raise ValueError('Case output must be a strict child of the delivery')
    for seed in (scene_seed, task_seed):
        if type(seed) is not int or not 0 <= seed < 2**31:
            raise ValueError('Case seeds must be integers in [0, 2**31)')
    config = dict(template)
    paths = dict(out_root='generated', jobs_root='jobs', cache_root='cache',
                 usage_ledger='usage.json', mdl_bake_cache='mdl-cache',
                 cuda_kernel_cache_root='cuda-cache', baseline_root='layout',
                 joint_request='request.json')
    config.update({key: str(root / value) for key, value in paths.items()})
    config.update(asset_bundle=None, seed=scene_seed, material_seed=scene_seed,
                  task_seed=task_seed, rplan_index=None,
                  rplan_seeds=os.environ.get(
                      'RHG_RPLAN_SEEDS',
                      str(repo / 'configs/floorplans/demo_floorplans.json')),
                  rplan_sampling='qualified_random', scene_count=1,
                  render_profile='none', render_quality='preview', render_device='CPU',
                  gpu='', threads=4, window_scenery=None, door_physics_worker_config=None,
                  stage_timeout_s=1800)
    return config
