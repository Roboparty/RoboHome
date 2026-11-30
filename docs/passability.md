# Whole-home passability

Can a person, or the G1 humanoid, walk from the entrance to every room and every door? Code: `src/passability.py` and `rule_passability` in
`src/room_audit_rules.py`. Tests: `tests/test_passability.py` (it reproduces an accepted scene whose dining table closed the way to the master bedroom).

The free space is the floor of every room minus the wall boxes (doors are gaps in them) minus the open door leaves minus every furniture
footprint that reaches into the walking band (0.05-1.8 m). It is eroded by the body radius, so a 7 cm gap between a table and a wall is
not a passage. With the saved shell geometry (`shell_geometry_input.json`) the real walls are used; without it the walls are rebuilt from the
room rectangles, doors and open connections.

| Radius | Meaning | Finding |
|---|---|---|
| 0.175 m | G1 body | `entrance_blocked`, `home_room_unreachable`, `home_door_unreachable` (fail; the blocking pieces are named) |
| 0.275 m | carrying a 0.55 m wide load | `home_carry_path_blocked` (one warning) |

The envelope layout applies the same idea inside each room (see [envelope layout](envelope-layout.md)). The audit gates acceptance; it does
not yet trigger the layout recovery.
