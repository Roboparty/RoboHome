"""Evidence-backed source-plan exclusions, including copied/frozen baselines."""
import re


POLICY = 'qualified_floorplans_v1'
EXCLUDED = {
    '26376': {
        'reason': 'master_living_door_blocked_by_exterior_walls_in_all_four_installations',
        'evidence': 'docs/floorplan-exclusion-26376-20261016.json',
    },
}


def exclusion(plan):
    identities = {str(plan.get('rplan_source_id', ''))}
    match = re.match(r'^rplan_(?:graph2plan|constrained)_(\d+)(?:_|$)', str(plan.get('plan_id', '')))
    if match:
        identities.add(match.group(1))
    for source_id in sorted(identities):
        if source_id in EXCLUDED:
            return dict(EXCLUDED[source_id], source_id=source_id, plan_id=plan.get('plan_id'))
    return None
