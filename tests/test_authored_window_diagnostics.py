"""Supplied openings fail with source-level evidence, never silent relocation."""
import copy
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from adaptive_shell import restore_authored_openings
import build_native_shell_case as shell


SOURCE = Path(__file__).resolve().parents[1] / 'fixtures/n1_scene_001_window_source.json'


def source_plan():
    # Original x_46731.json used by n1_scene_001, seed 11043; preserved verbatim.
    # The plan is RPLAN-derived and is not distributed; place it locally to run these checks.
    if not SOURCE.is_file():
        pytest.skip('RPLAN-derived fixture is not distributed: ' + SOURCE.name)
    return json.loads(SOURCE.read_text())['plans'][0]


def dining_window(plan):
    return next(w for w in plan['windows'] if w['window_id'] == 'window__dining__e')


def test_original_source_reports_exact_conflict_and_keeps_inputs_unchanged():
    supplied = source_plan()
    generated = copy.deepcopy(supplied)
    before = copy.deepcopy(supplied)
    with pytest.raises(ValueError) as error:
        restore_authored_openings(generated, supplied)
    diagnostic = getattr(error.value, 'diagnostic', None)
    assert diagnostic is not None, 'invalid source opening must carry actionable diagnostics'
    assert diagnostic['schema'] == 'rhg.authored-window-validation.v1'
    assert diagnostic['window_id'] == 'window__dining__e'
    assert diagnostic['room_id'] == 'dining'
    assert diagnostic['window_interval_m'] == [5.995, 7.125]
    assert diagnostic['wall_orientation'] == 'V'
    assert diagnostic['wall_line_m'] == 8.251
    assert diagnostic['room_bounds_m'] == [5.446, 4.257, 8.251, 7.465]
    assert diagnostic['legal_exterior_intervals_m'][0] == pytest.approx([6.055, 7.265])
    assert diagnostic['opening_conflicts'] == [dict(
        opening_id='door__entry__dining', opening_kind='door',
        interval_m=[4.655, 5.655], gap_m=.34, minimum_gap_m=.4, deficit_m=.06)]
    assert 'Correct the supplied window' in diagnostic['remediation']
    assert 'window__dining__e' in str(error.value)
    assert 'door__entry__dining' in str(error.value)
    assert supplied == before == generated


@pytest.mark.parametrize('marker', [None, 'fixed', 'locked', 'authored', 'preserve_opening'])
def test_valid_supplied_window_is_kept_exactly_even_with_generator_provenance(marker):
    supplied = source_plan()
    window = dining_window(supplied)
    # Exactly the established 0.40 m minimum gap, no relaxed tolerance.
    window.update(window_interval_m=[6.055, 7.125], window_width_m=1.07)
    if marker:
        window[marker] = True
    before = copy.deepcopy(supplied)
    restored = restore_authored_openings(copy.deepcopy(supplied), supplied)
    assert restored['windows'] == before['windows']
    assert supplied == before


@pytest.mark.parametrize('interval,gap,deficit', [([6.054, 7.125], .399, .001),
                                                ([5.5, 7.125], -.155, .555)])
def test_fixed_invalid_windows_report_gap_and_overlap_without_moving(interval, gap, deficit):
    supplied = source_plan()
    window = dining_window(supplied)
    window.update(fixed=True, window_interval_m=interval, window_width_m=interval[1]-interval[0])
    with pytest.raises(ValueError) as error:
        restore_authored_openings(supplied, supplied)
    diagnostic = getattr(error.value, 'diagnostic', None)
    assert diagnostic is not None
    assert diagnostic['opening_conflicts'][0]['gap_m'] == gap
    assert diagnostic['opening_conflicts'][0]['deficit_m'] == deficit
    assert window['window_interval_m'] == interval


def test_non_exterior_window_diagnostic_exposes_wall_and_no_legal_interval():
    supplied = source_plan()
    window = dining_window(supplied)
    window['wall_line_m'] = 7.0
    with pytest.raises(ValueError) as error:
        restore_authored_openings(supplied, supplied)
    diagnostic = getattr(error.value, 'diagnostic', None)
    assert diagnostic is not None
    assert diagnostic['wall_line_m'] == 7.0
    assert diagnostic['legal_exterior_intervals_m'] == []
    assert diagnostic['opening_conflicts'] == []


def test_prepare_persists_diagnostic_before_mesh_or_metric_compilation(tmp_path):
    supplied = source_plan()
    native = SimpleNamespace(
        add_plan_topology=lambda plan, **kwargs: copy.deepcopy(plan),
        apply_scene_envelope_contract_v16_21p=lambda plan: plan,
        build_metric_layout_contract_v14=Mock())
    args = SimpleNamespace(engine=tmp_path, case=tmp_path / 'case', prompt_file=None,
        description='', floorplan_image=None, seed=11043, rootfs=None, execute=True)
    with patch.dict(os.environ), patch.object(sys, 'path', list(sys.path)), \
            patch.object(shell, 'DEFAULT_ENGINE', tmp_path), \
            patch.object(shell, 'select_rplan', return_value=(supplied, {})), \
            patch.object(shell.importlib, 'import_module', return_value=native), \
            patch.object(shell, 'run_logged') as build:
        result = shell.prepare(args)
    assert result['status'] == 'failed'
    assert result['passed'] is False
    assert result.get('diagnostic', {}).get('window_id') == 'window__dining__e'
    saved = json.loads((args.case / 'native_shell_result.json').read_text())
    assert saved['diagnostic'] == result['diagnostic']
    native.build_metric_layout_contract_v14.assert_not_called()
    build.assert_not_called()
    assert not list(args.case.rglob('*.blend'))
