"""Coordinate bounded recovery attempts before the original request is bound."""
from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import shutil

from furnishing_fulfillment import fingerprint

POLICY = 'shared_recovery_budget_v1'
NON_SEARCH_FRACTION = .25


def positive_seconds(value, field='search.max_seconds_total'):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError(field+' must be a positive finite number')
    return value


def _solve_cap(value):
    """[claude] 0 = no extra cap. Observed passed solves: max 183 s over 102 solves."""
    if value is None:
        raw = os.environ.get('RHG_RECOVERY_SOLVE_CAP_S', '').strip()
        value = float(raw) if raw else 0
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('invalid_recovery_solve_cap')
    return value


def configure(request, runtime, solve_cap_s=None):
    """Opt in to a lower solve cap; return None without changing default policy.

    Reserve initial solve + three recorded replacements + a simplified solve.
    The 25% reserve covers retry preparation/native work, not a guarantee of
    completion: expensive preparation still stops at the existing controller cap.
    """
    from layout_recovery import BUDGET_OMISSION_MIN_ATTEMPTS, recovery_limits
    limits = recovery_limits(runtime)
    if limits.get('search_policy') != POLICY:
        return None
    search = request.setdefault('search', {})
    if not isinstance(search, dict):
        raise ValueError('search must be an object')
    original = copy.deepcopy(request)
    declared = positive_seconds(search.get('max_seconds_total', 1800))
    needed = BUDGET_OMISSION_MIN_ATTEMPTS + 2
    slots = min(limits['max_attempts'], needed)
    reserve = limits['max_elapsed_s'] * NON_SEARCH_FRACTION
    share = math.floor((limits['max_elapsed_s'] - reserve) / slots * 1000) / 1000
    cap = _solve_cap(solve_cap_s)
    effective = min(declared, share, cap) if cap > 0 else min(declared, share)
    search['max_seconds_total'] = effective
    unchanged = copy.deepcopy(request)
    unchanged['search'] = copy.deepcopy(original['search'])
    if unchanged != original:
        raise ValueError('Budget coordination changed non-budget request fields')
    extra = dict(solve_cap_s=cap) if cap > 0 else {}
    return dict(schema='rhg.recovery-search-budget.v1', policy=POLICY, **extra,
        controller_limits={k: limits[k] for k in ('max_attempts','max_elapsed_s','search_policy')},
        replacement_attempts_before_omission=BUDGET_OMISSION_MIN_ATTEMPTS,
        solve_slots=slots, slots_needed_for_optional_retry=needed,
        optional_retry_slot_reserved=slots == needed,
        non_search_reserve_s=reserve, per_solve_allocation_s=share,
        input_search=original['search'], effective_search=copy.deepcopy(search),
        input_request_sha256=fingerprint(original),
        effective_source_request_sha256=fingerprint(request),
        request_scope='only search.max_seconds_total may decrease; original furniture and pins are preserved',
        guarantee='reserved planning budget only; preparation and native work still consume the unchanged cooperative controller limit')


def validate(case):
    case = Path(case)
    receipt = json.loads((case/'recovery_search_budget.json').read_text())
    original = json.loads((case/'source_request.json').read_text())
    runtime = json.loads((case/'runtime.json').read_text())
    reconstructed = copy.deepcopy(original)
    reconstructed['search'] = copy.deepcopy(receipt['input_search'])
    expected = configure(reconstructed, runtime, solve_cap_s=receipt.get('solve_cap_s', 0))
    if receipt != expected or reconstructed != original:
        raise ValueError('recovery_search_budget_receipt_mismatch')
    selected = json.loads((case/'request.json').read_text())
    selected_seconds = positive_seconds(selected.get('search',{}).get('max_seconds_total'))
    if selected_seconds > receipt['effective_search']['max_seconds_total']:
        raise ValueError('selected_request_exceeds_coordinated_search_budget')
    return receipt


def copy_to_retry(root_case, next_case):
    """Preserve and recheck the root budget proof; old cases need no new receipt."""
    root_case, next_case = Path(root_case), Path(next_case)
    source = root_case/'recovery_search_budget.json'
    if not source.is_file():
        return
    validate(root_case)
    destination = next_case/source.name
    if destination.exists():
        raise FileExistsError('Retry budget receipt already exists: '+str(destination))
    shutil.copy2(source, destination)
    validate(next_case)
