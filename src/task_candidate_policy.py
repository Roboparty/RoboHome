"""Task metadata rules shared by early discovery and final native binding.

Missing assembly metadata is not a requirement to prove that a cup is usable.
Known compounds stay excluded for a single-object manipulation task. Actual
source identity, collision, support and robot execution have their own gates.
"""
import math

MAX_GRIP_M = 0.13135820576568538
SUPPORT_HEIGHT_M = (0.4, 1.3)
COUNTER_COOKTOP_MAX_HEIGHT_M = .25
FLOOR_RANGE_HEIGHT_M = (.75, 1.10)
FLOOR_RANGE_MAX_DEPTH_M = .90
FLOOR_RANGE_WIDTH_M = (.45, 1.30)
FLOOR_RANGE_COUNTER_GAP_M = .12


def cooking_appliance_mode(dimensions):
    """'counter_cooktop', 'floor_range' or None, from the measured [x, y, z] size alone."""
    if not (isinstance(dimensions, (list, tuple)) and len(dimensions) == 3
            and all(type(v) in (int, float) and v == v and v > 0 for v in dimensions)):
        return None
    height = dimensions[2]
    depth, width = sorted(dimensions[:2])
    if height <= COUNTER_COOKTOP_MAX_HEIGHT_M:
        return 'counter_cooktop'
    if (FLOOR_RANGE_HEIGHT_M[0] <= height <= FLOOR_RANGE_HEIGHT_M[1]
            and FLOOR_RANGE_WIDTH_M[0] <= depth <= FLOOR_RANGE_MAX_DEPTH_M and width <= FLOOR_RANGE_WIDTH_M[1]):
        return 'floor_range'
    return None



def task_semantic_key(entity):
    return (entity.get('binding_semantic_key') or entity.get('procedural_kind')
            or entity.get('category') or entity.get('role'))


def single_object_task(entity, request):
    return (entity.get('task_requires_single_object') is True or any(
        task.get('kind') in {'grasp', 'lift'} and
        task.get('subject_entity_id') == entity.get('entity_id')
        for task in request.get('tasks', [])))


def task_candidate_reason(entity, candidate, request, evidence=None, *, metadata_only=False,
                          semantic_key=None):
    key = semantic_key or task_semantic_key(entity)
    # The compiler's table_cup procedural kind is the same task cup role.
    if key == 'table_cup':
        key = 'cup'
    parent_id = entity.get('supported_by_entity_id') or entity.get('support_entity_id')
    parent = next((e for e in request.get('entities', []) if e.get('entity_id') == parent_id), None)
    counter_cooktop = key == 'cooktop' and parent is not None and task_semantic_key(parent) == 'kitchen_counter'
    if key in {'cup', 'coffee_table'} or counter_cooktop:
        dims = candidate.get('source_dimensions_m') or candidate.get('dimensions_m')
        valid = (isinstance(dims, (list, tuple)) and len(dims) == 3 and all(
            type(v) in (int, float) and math.isfinite(v) and v > 0 for v in dims))
        if not valid:
            if not metadata_only:
                return 'missing_valid_native_dimensions'
        elif key == 'cup' and max(dims[:2]) > MAX_GRIP_M:
            return 'g1_conservative_lateral_grip_limit'
        elif key == 'coffee_table' and not SUPPORT_HEIGHT_M[0] <= dims[2] <= SUPPORT_HEIGHT_M[1]:
            return 'g1_nominal_support_height_range'
        elif counter_cooktop and cooking_appliance_mode(dims) is None:
            return 'cooking_appliance_dimensions_unsupported'
    if key == 'cup' and single_object_task(entity, request):
        source = evidence or {}
        matched = (not source.get('qualification_error') and source.get('asset_id') == candidate.get('asset_id')
            and all(source.get(field) == candidate.get(actual) for field, actual in (
                ('source_sha256', 'asset_sha256'), ('runtime_sha256', 'runtime_sha256'),
                ('canonical_transform', 'canonical_transform'))))
        if matched and (source.get('authored_source') or {}).get('has_multiple_objects') is True:
            return 'task_requires_single_object_source_is_compound'
    return None
