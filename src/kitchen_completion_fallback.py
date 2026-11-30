"""One bounded recovery for optional scene geometry; integrity errors propagate."""
import copy
import json
from pathlib import Path


class OptionalGeometryFailure(ValueError):
    def __init__(self, reason, diagnostics):
        super().__init__(reason)
        self.diagnostics = diagnostics


def run_with_fallback(build, output, verify_integrity):
    output = Path(output)
    rejected = output.with_name(output.name + '.rejected')
    if output.exists() or rejected.exists():
        raise ValueError('Output or rejected diagnostics already exists')
    try:
        return build(core_only=False, fallback_reason=None)
    except OptionalGeometryFailure as error:
        # Never allow recovery to hide changed inputs or evidence.
        verify_integrity()
        reason = dict(reason=str(error), diagnostics=error.diagnostics,
                      rejected_directory=str(rejected), status='rejected')
        if output.exists():
            output.rename(rejected)
        else:
            rejected.mkdir(parents=True)
        (rejected/'rejection.json').write_text(json.dumps(reason, indent=2))
        # Deliberately outside a retry loop. A failed core build propagates.
        return build(core_only=True, fallback_reason=reason)


def core_layout(manifest, catalog, reason):
    rooms = [r for r in manifest['floor_plan']['rooms'] if r.get('room_type') == 'kitchen']
    if len(rooms) != 1:
        raise ValueError('Exactly one kitchen required')
    rid = rooms[0]['room_id']
    return dict(existing_entities=copy.deepcopy([e for e in manifest['entities'] if e.get('room_id') == rid]),
                added_entities=[], omissions=[dict(asset_id=c['asset_id'], reason='Core-only fallback: '+reason['reason']) for c in catalog],
                alternatives_evaluated=0, elapsed_seconds=0., stopping_cause='core_only_fallback', unit_scale=1.,
                metrics=dict(new_function_counts=dict(kitchen_counter=0,upper_cabinet=0,range_hood=0),
                             added_counter_length_m=0., target_counter_length_m=None,
                             closest_fridge_landing_distance_m=None, static_aisle_proxy_m=None,
                             unresolved_states=['Optional completion rejected; original core retained', reason['reason']]))
