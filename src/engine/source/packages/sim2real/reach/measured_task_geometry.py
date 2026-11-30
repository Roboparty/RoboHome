"""Derive task support heights from the measured composition for each scene."""
import math


def support_heights(task,composition):
    entities={row['entity_id']:row for row in composition['entities']}
    obj=entities[task['movable_object_entity_id']]
    source=entities[task['source_support_entity_id']]
    target=entities[task['target_support_entity_id']]
    if obj.get('parent_entity_id')!=source['entity_id']:
        raise ValueError('Measured pickup support identity differs')
    for row in (obj,source,target):
        if (len(row['dimensions_m'])!=3 or not math.isfinite(row['base_z_m'])
                or not all(math.isfinite(v) and v>0 for v in row['dimensions_m'])):
            raise ValueError('Invalid measured support dimensions')
    heights=tuple(row['base_z_m']+row['dimensions_m'][2] for row in (source,target))
    expected=(task['pick']['position_xyz_m'][2]-obj['dimensions_m'][2]/2,
              task['place']['position_xyz_m'][2]-obj['dimensions_m'][2]/2)
    if any(not math.isfinite(v) for v in expected) or any(abs(a-b)>.001 for a,b in zip(heights,expected)):
        raise ValueError('Task endpoint height differs from measured support')
    return heights
