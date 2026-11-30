"""Request-bound pose repair restrictions layered over native physical checks."""
from __future__ import annotations

import copy
import json
import math


SCHEMA = 'rhg.search-constraints.v1'
TOLERANCE = 1e-6
_SOURCE_FIELDS = ('asset_sha256', 'runtime_sha256', 'source', 'canonical_path',
                  'runtime_path', 'canonical_transform', 'source_dependency_sha256',
                  'source_geometry_probe_key', 'source_component_provenance',
                  'source_geometry_variant', 'source_derivation_provenance',
                  'canonical_front_axis')
_RECORD_FIELDS = ('pool_candidate_key', 'record_id', 'candidate_record_id')
_IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def _derived_floor_parent(entity):
    relation = entity.get('derived_support_relation') or {}
    if (relation.get('source') == 'actual_floor_cover_mesh_and_furniture_bottom_contacts'
            and relation.get('authored_support_parent_entity_id') is None
            and not entity.get('supported_by_entity_id')):
        return relation.get('added_support_parent_entity_id')
    return None


def restore_authored_support(entities):
    """Derived rug contacts are resolved after furniture, not authored dependencies."""
    for entity in entities:
        parent = _derived_floor_parent(entity)
        if parent and entity.get('support_entity_id') == parent:
            entity.pop('support_entity_id')


def floor_cover_inputs(assigned, room_id):
    """Re-evaluate prior rug lifts from ground contacts through the real resolver."""
    result = dict(assigned)
    deltas = {}
    for eid, entity in assigned.items():
        if entity['room_id'] != room_id or not _derived_floor_parent(entity):
            continue
        original_z = entity['derived_support_relation'].get('original_floor_height_m', 0.)
        deltas[eid] = original_z - entity.get('base_z_m', 0.)
        updated = dict(entity, base_z_m=original_z)
        if updated.get('support_entity_id') == _derived_floor_parent(entity):
            updated.pop('support_entity_id')
        for field in ('derived_support_relation', 'floor_cover_contact_evidence'):
            updated.pop(field, None)
        result[eid] = updated
    pending = set(assigned) - set(deltas)
    for _ in range(len(pending)):
        changed = False
        for eid in list(pending):
            entity = assigned[eid]
            parent = entity.get('supported_by_entity_id') or entity.get('support_entity_id')
            if entity['room_id'] != room_id or parent not in deltas:
                continue
            delta = deltas[parent]
            updated = dict(entity, base_z_m=entity.get('base_z_m', 0.) + delta)
            if entity.get('selected_support_surface'):
                updated['selected_support_surface'] = dict(entity['selected_support_surface'])
                updated['selected_support_surface']['surface_z_world_m'] += delta
            updated.pop('floor_cover_ancestor_height_delta_m', None)
            result[eid] = updated
            deltas[eid] = delta
            pending.remove(eid)
            changed = True
        if not changed:
            break
    return result


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(name + ' must be a nonempty string')
    return value


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(name + ' must be finite numeric data')
    return value


def _vector(value, size, name, positive=False):
    if not isinstance(value, list) or len(value) != size:
        raise ValueError(name + ' must contain ' + str(size) + ' numbers')
    for item in value:
        if _number(item, name) <= 0 and positive:
            raise ValueError(name + ' must be positive')
    return value


def _records(row):
    records = [row[key] for key in _RECORD_FIELDS if row.get(key) is not None]
    for field in ('real_asset_binding', 'binding', 'style_attribute_consumption'):
        nested = row.get(field)
        if nested is not None:
            if not isinstance(nested, dict):
                raise ValueError(field + ' must be an object')
            # Attribute release record IDs identify annotations, not pool variants.
            fields = ('pool_candidate_key',) if field == 'style_attribute_consumption' else _RECORD_FIELDS
            records.extend(nested[key] for key in fields if nested.get(key) is not None)
    for value in records:
        _text(value, 'candidate record identity')
    if len(set(records)) > 1:
        raise ValueError('Conflicting candidate record identities')
    return records[0] if records else None


def _pose_matches(pose, row):
    return (pose.get('asset_id') == row['asset_id']
            and all(abs(a - b) <= TOLERANCE for key in ('center_xy_m', 'dimensions_m')
                    for a, b in zip(pose[key], row[key]))
            and abs(pose['yaw_deg'] - row['yaw_deg']) <= TOLERANCE
            and abs(pose.get('base_z_m', 0) - row['base_z_m']) <= TOLERANCE)


def _rectangle(box, center=(0., 0.), yaw=0.):
    x0, y0, x1, y1 = box
    angle = math.radians(yaw)
    c, s = math.cos(angle), math.sin(angle)
    return [(center[0] + c*x - s*y, center[1] + s*x + c*y)
            for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]


def _intersects(a, b):
    # The separating axis test keeps diagonal OBBs out of unrelated AABB corners.
    for polygon in (a, b):
        for p, q in zip(polygon, polygon[1:] + polygon[:1]):
            dx, dy = q[0] - p[0], q[1] - p[1]
            length = math.hypot(dx, dy)
            axis = (-dy/length, dx/length)
            projections = [[x*axis[0] + y*axis[1] for x, y in points] for points in (a, b)]
            if min(map(max, projections)) - max(map(min, projections)) <= 1e-9:
                return False
    return True


class RepairConstraints:
    def __init__(self, request, manifest=None):
        self.enabled = 'search_constraints' in request
        self.request_sha256 = request.get('_sha256')
        data = request.get('search_constraints') if self.enabled else {'schema': SCHEMA}
        if not isinstance(data, dict) or data.get('schema') != SCHEMA:
            raise ValueError('Expected ' + SCHEMA)
        try:
            json.dumps(data, allow_nan=False)
        except (ValueError, TypeError) as error:
            raise ValueError('search_constraints must be finite JSON data') from error
        self.data = copy.deepcopy(data)
        declared = [r['entity_id'] for r in request['furniture']]
        if len(set(declared)) != len(declared):
            raise ValueError('Duplicate request entity_id')
        ids = set(declared)
        entities = {r['entity_id']: r for r in manifest['entities']} if manifest is not None else {}
        rooms = {r['room_id'] for r in manifest['floor_plan']['rooms']} if manifest is not None else None

        def rows(name):
            values = self.data.get(name, [])
            if not isinstance(values, list):
                raise ValueError(name + ' must be an array')
            return values

        def pose(row):
            if not isinstance(row, dict):
                raise ValueError('Constraint pose must be an object')
            eid = _text(row.get('entity_id'), 'entity_id')
            if eid not in ids:
                raise ValueError('Unknown constraint entity_id: ' + eid)
            _text(row.get('asset_id'), 'asset_id')
            _vector(row.get('center_xy_m'), 2, 'center_xy_m')
            _vector(row.get('dimensions_m'), 3, 'dimensions_m', positive=True)
            _number(row.get('yaw_deg'), 'yaw_deg')
            _number(row.get('base_z_m'), 'base_z_m')
            if 'source_dimensions_m' in row:
                _vector(row['source_dimensions_m'], 3, 'source_dimensions_m', positive=True)
            if 'canonical_transform' in row:
                _vector(row['canonical_transform'], 16, 'canonical_transform')
            if 'uniform_scale' in row:
                _number(row['uniform_scale'], 'uniform_scale')
            if 'room_id' in row and eid in entities and row['room_id'] != entities[eid]['room_id']:
                raise ValueError('Constraint room differs from immutable entity room: ' + eid)
            _records(row)
            return eid

        def indexed(name):
            result = {}
            for row in rows(name):
                eid = pose(row)
                if eid in result:
                    raise ValueError('Duplicate ' + name + ' entity_id: ' + eid)
                result[eid] = row
            return result

        self.fixed = indexed('fixed_entities')
        self.asset_locks = indexed('asset_locks')
        if self.asset_locks and set(self.asset_locks) != ids:
            raise ValueError('asset_locks must cover every task entity')
        self.nogoods = rows('nogoods')
        seen = set()
        for clause in self.nogoods:
            if not isinstance(clause, dict):
                raise ValueError('nogood must be an object')
            _text(clause.get('code'), 'nogood code')
            values = clause.get('entities')
            if not isinstance(values, list) or not values:
                raise ValueError('nogood entities must be a nonempty array')
            members = [pose(row) for row in values]
            if len(set(members)) != len(members):
                raise ValueError('Duplicate nogood entity_id')
            key = json.dumps(clause, sort_keys=True)
            if key in seen:
                raise ValueError('Duplicate nogood')
            seen.add(key)
        self.reservations = rows('reservations')
        seen = set()
        for reservation in self.reservations:
            if not isinstance(reservation, dict):
                raise ValueError('reservation must be an object')
            room_id = _text(reservation.get('room_id'), 'reservation room_id')
            if rooms is not None and room_id not in rooms:
                raise ValueError('Unknown reservation room_id: ' + room_id)
            _text(reservation.get('purpose'), 'reservation purpose')
            box = _vector(reservation.get('bounds_xy_m'), 4, 'bounds_xy_m')
            if box[0] >= box[2] or box[1] >= box[3]:
                raise ValueError('bounds_xy_m must have positive area')
            exempt = reservation.get('exempt_entity_ids', [])
            if (not isinstance(exempt, list) or any(not isinstance(eid, str) or eid not in ids for eid in exempt)
                    or len(set(exempt)) != len(exempt)):
                raise ValueError('Invalid or duplicate exempt_entity_ids')
            parent = reservation.get('support_entity_id')
            scope = reservation.get('occupancy_scope', 'volume')
            if scope not in ('volume', 'supported_children') or scope == 'supported_children' and not parent:
                raise ValueError('Invalid reservation occupancy_scope')
            if 'support_entity_id' in reservation:
                if not isinstance(parent, str) or parent not in ids:
                    raise ValueError('Unknown reservation support_entity_id')
                if parent in entities and entities[parent]['room_id'] != room_id:
                    raise ValueError('Reservation support belongs to another room')
            if 'z_range_m' in reservation:
                z = _vector(reservation['z_range_m'], 2, 'z_range_m')
                if z[0] >= z[1]:
                    raise ValueError('z_range_m must have positive height')
            key = json.dumps(reservation, sort_keys=True)
            if key in seen:
                raise ValueError('Duplicate reservation')
            seen.add(key)

    def candidate_error(self, eid, candidate):
        if eid not in self.asset_locks and eid not in self.fixed:
            return None
        try:
            _vector(candidate.get('dimensions_m'), 3, 'candidate dimensions_m', positive=True)
        except ValueError:
            return 'repair_invalid_native_dimensions'
        for lock in (self.asset_locks.get(eid), self.fixed.get(eid)):
            if lock is None:
                continue
            if candidate['asset_id'] != lock['asset_id']:
                return 'repair_locked_asset_mismatch'
            for key in ('dimensions_m', 'source_dimensions_m'):
                if key in lock and any(abs(a-b) > TOLERANCE for a, b in zip(lock[key], candidate['dimensions_m'])):
                    return 'repair_locked_native_dimensions_mismatch'
            if abs(lock.get('uniform_scale', 1.) - 1.) > TOLERANCE:
                return 'repair_lock_requires_non_native_scale'
            record = _records(lock)
            if record is not None and candidate.get('pool_candidate_key') != record:
                return 'repair_locked_record_mismatch'
            for key in _SOURCE_FIELDS:
                actual = candidate.get(key)
                if key == 'runtime_path':
                    actual = actual or candidate.get('canonical_path')
                elif key == 'runtime_sha256':
                    actual = actual or candidate.get('asset_sha256')
                elif key == 'canonical_transform':
                    actual = actual or _IDENTITY
                if lock.get(key) is not None and actual != lock[key]:
                    return 'repair_locked_' + key + '_mismatch'
            if lock.get('source_sha256') and candidate.get('asset_sha256') != lock['source_sha256']:
                return 'repair_locked_source_sha256_mismatch'
        return None

    def assignment_errors(self, assigned, complete=False):
        errors = []
        for eid, row in self.fixed.items():
            if eid in assigned and not _pose_matches(assigned[eid], row):
                errors.append(dict(reason='repair_fixed_pose_changed', entity_id=eid))
            elif complete and eid not in assigned:
                errors.append(dict(reason='repair_fixed_entity_missing', entity_id=eid))
        for clause in self.nogoods:
            if all(row['entity_id'] in assigned and _pose_matches(assigned[row['entity_id']], row)
                   for row in clause['entities']):
                errors.append(dict(reason='repair_joint_nogood', code=clause['code'],
                                   entity_ids=[row['entity_id'] for row in clause['entities']]))
        for index, reservation in enumerate(self.reservations):
            parent_id = reservation.get('support_entity_id')
            if parent_id and parent_id not in assigned:
                if complete:
                    errors.append(dict(reason='repair_reservation_support_missing', entity_id=parent_id))
                continue
            parent = assigned[parent_id] if parent_id else None
            box = _rectangle(reservation['bounds_xy_m'], parent['center_xy_m'], parent['yaw_deg']) if parent else _rectangle(reservation['bounds_xy_m'])
            for eid, entity in assigned.items():
                if entity['room_id'] != reservation['room_id'] or eid in reservation.get('exempt_entity_ids', []):
                    continue
                if reservation.get('occupancy_scope') == 'supported_children':
                    support = (entity.get('supported_by_entity_id') or entity.get('support_entity_id')
                               or entity.get('parent_entity_id'))
                    if support != parent_id:
                        continue
                z = reservation.get('z_range_m')  # Heights remain in world meters, including support-local XY.
                if z and min(entity.get('base_z_m', 0) + entity['dimensions_m'][2], z[1]) <= max(entity.get('base_z_m', 0), z[0]) + 1e-9:
                    continue
                width, depth = entity['dimensions_m'][:2]
                footprint = _rectangle([-width/2, -depth/2, width/2, depth/2], entity['center_xy_m'], entity['yaw_deg'])
                if _intersects(footprint, box):
                    errors.append(dict(reason='repair_reserved_volume', entity_id=eid,
                                       reservation_index=index, purpose=reservation['purpose']))
        return errors

    def report(self, enforced=False):
        return dict(schema=SCHEMA, enforced=bool(self.enabled and enforced),
                    request_sha256=self.request_sha256,
                    fixed_entity_ids=sorted(self.fixed), asset_locked_entity_ids=sorted(self.asset_locks),
                    consumed_counts=dict(fixed_entities=len(self.fixed), asset_locks=len(self.asset_locks),
                                         nogoods=len(self.nogoods), reservations=len(self.reservations)),
                    pose_tolerance_m=TOLERANCE, yaw_tolerance_deg=TOLERANCE,
                    reservation_geometry='oriented_native_dimensions', reservation_z_frame='world')
