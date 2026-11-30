# Envelope layout

A room is a 3-D voxel grid (5 cm cells, inner room size by wall height). Every piece of furniture or appliance is first an *envelope*:
a box with a meaning (`bed`, `wardrobe`, `range_hood`, `mirror`, ...). Envelopes are placed procedurally; assets are put in place of the
envelopes afterwards. The grid is 3-D because wall-mounted pieces (upper cabinet, range hood, mirror, wall television), ceiling pieces
(ceiling lamp) and pieces standing on others (television on its console, lamp on a bedside table) need a height range, not a footprint.

Code: `src/engine/source/scripts/internal/scene_generation/real_assets/envelope_layout.py`. Tests: `test_envelope_layout.py`.

## Mounts

`floor`, `wall` (lowest point `z0`, back on a wall, above its target), `ceiling`, `surface` (on a parent), `cover` (rug: no volume; each
other envelope is wholly on it or wholly off it, which avoids a rug that only half covers a piece).

## Solver

Depth-first search over the pieces in priority order. A dependent piece (television, lamp, nightstand, coffee table, chairs) is placed
right after its anchor so a bad anchor pose is dropped at once. Candidate poses: back flush on a wall (sliding along it), free poses on a
0.2 m grid, corners. Checks on the grid:

- door zones (0.7 m deep) and window zones (from sill + 0.1 m to the head, 0.15 m deep) are reserved for all pieces; a shower may stand under a high bathroom window;
- the strip in front of a piece (wardrobe 0.6 m, counter 0.75 m, toilet 0.5 m, ...) must lie inside the room and be free of other envelopes; a bed keeps one open side;
- every door of the room must stay reachable from every other door for a body of 0.175 m radius; a 0.55 m wide load (radius 0.275 m) is tried first and the body radius is the fallback.

Sizes are upper bounds. With a candidate pool the sizes no asset can fill are dropped, and an asset larger than every prior (up to 1.3x) gets
an envelope of its own size as a last option.

## Replacing envelopes by assets

`fit(envelope, candidate)` accepts an asset when its semantic matches, no side is longer than the envelope's (1 cm tolerance) and it fills
at least the minimum share of the envelope footprint (0.45 unless the semantic says otherwise). The asset keeps the envelope's back plane;
wall pieces are centred in height, ceiling pieces hang from the ceiling. Pieces placed beside another lean toward it and chairs slide to
0.04 m from their table, always inside their envelope, so replacing envelopes cannot create a collision, a blocked door or a lost clearance.

## In the chain

`joint_layout.solve` calls `apply_to_entities` when `search.envelope_layout` is set (see [configuration](configuration.md)). Only the centre,
the contract yaw and the wall anchor of an entity change; the existing search still runs on real assets and treats them as ordering
preferences. `positions()` rejects a candidate larger than the entity's envelope. A room with a frozen entity, or one the envelopes cannot
complete, keeps its previous poses.

## Limits

Envelopes are boxes; the real footprint is checked by `joint_layout`. Wall and ceiling pieces were exercised as synthetic envelopes
without assets. The kitchen sink needs certified counter-and-sink pairs.
