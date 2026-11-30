# Window rules

Rules for residential window openings and glazing (GB 50096-2011, GB 55038-2025 and JGJ 113-2015 as summarised in the project notes; check
the figures against the current editions before relying on them). Code: `src/engine/source/scripts/internal/scene_generation/window_rules.py`.
Tests: `test_window_rules.py`, `test_window_generation.py`, `test_window_audit.py`.

| Room | Opening (w x h) | Sill | Daylight | Ventilation |
|---|---|---|---|---|
| bedroom | 1.5-1.8 x 1.5 m | 0.9 m | window-to-floor ratio >= 1/7 | openable >= 1/20 of the floor |
| living room | 2.4-3.6 x 1.5 m | 0.9 m | >= 1/7 | >= 1/20 |
| dining room | 1.2-1.8 x 1.5 m | 0.9 m | >= 1/7 (advice) | - |
| kitchen | 1.2-1.5 x 1.35 m | 1.05 m | >= 1/7 | >= 1/10 and >= 0.6 m2 |
| bathroom | 0.6-0.9 x 0.9 m, frosted | 1.5 m | - | >= 1/10 and >= 0.6 m2 |
| balcony | width of the main opening (unchanged) | 0.9 m | - | - |

The part of an opening lower than 0.5 m does not count towards the ratio; deep rooms and light through a balcony ask for a margin. A second
window on another exterior wall is added when one wall cannot reach the ratio. Openings keep >= 0.4 m of wall to doors, other windows and
corners, and the head stays 0.25 m below the ceiling.

Glazing is recorded per window (`glazing`): leaf layout (casement leaves 0.5-0.9 m, sliding leaves 0.9-1.5 m in two or three), a fixed
transom of 0.5 m for windows 1.8 m or taller, glass build `5+12A+5`, or `6+12A+6 tempered` when a pane is larger than 1.5 m2, the bottom
edge is lower than 0.5 m, the building has 7 storeys or more (the storey count is unknown here, so this is not applied) or it is a balcony
door; bathroom glass is frosted. The shell builder draws mullions, transoms and frosted glass from this record.

## Notes

- The plan carries a provisional wall height while the windows are laid out; the real one is applied afterwards in
  `apply_scene_envelope_contract_v16_21p`, which now also refreshes the glazing record and the per-room summary. The window helpers use the
  configured wall height (`SCENE_WALL_HEIGHT_M`).
- `RHG_WINDOW_RULES=0` restores the fixed windows (1.5 / 1.65 / 1.2 m wide, sill 0.9 m, no bathroom window).
- The audit (`rule_windows`) reports ratio, ventilation, geometry, sill protection, glass and furniture in front of a window as warnings.
