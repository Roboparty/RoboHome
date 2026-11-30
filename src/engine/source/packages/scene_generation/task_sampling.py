"""Replayable ordering of measured task parameters, before route validation."""
import random

MAX_TASK_CANDIDATE_ATTEMPTS=256


def candidate_pairs(starts,goals,seed):
    if type(seed) is not int or not 0<=seed<2**31:
        raise ValueError('Task seed must be an integer in [0, 2**31)')
    rows=[dict(start_xy=list(start),goal_offset_xy=list(goal),original_start_rank=i,original_goal_rank=j)
          for i,start in enumerate(starts) for j,goal in enumerate(goals)]
    random.Random(seed).shuffle(rows)
    return rows[:MAX_TASK_CANDIDATE_ATTEMPTS]
