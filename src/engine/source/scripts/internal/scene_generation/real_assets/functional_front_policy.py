"""Semantic front requirements shared by candidate consumers and scene audits."""

DIRECTIONAL_ROLES = frozenset({
    'sofa', 'bed', 'wardrobe', 'desk', 'television', 'tv', 'monitor', 'toilet',
    'cabinet', 'upper_cabinet', 'wall_cabinet', 'kitchen_cabinet', 'media_console',
    'armchair', 'chair', 'dining_chair', 'refrigerator', 'fridge', 'range_hood',
    'oven', 'microwave', 'dishwasher', 'washing_machine', 'sink', 'kitchen_sink',
    'vanity', 'bookcase', 'bookshelf', 'dresser', 'nightstand', 'cooktop', 'mirror',
    'kitchen_wall_cabinet', 'bathroom_sink', 'vanity_table', 'kitchen_counter',
    'shower', 'laboratory_cabinet',
})


def has_facing_relation(request, entity):
    return any((r.get('subject') == entity.get('entity_id') and r.get('kind') == 'faces')
               or (r.get('object') == entity.get('entity_id') and r.get('kind') == 'in_front_of')
               or (r.get('kind') == 'aligned_front' and entity.get('entity_id') in (r.get('subject'),r.get('object')))
               for r in request.get('relations', []))


def requires_qualified_front(request, entity):
    # A false optional flag must not override a role's semantic requirement.
    eid=entity.get('entity_id')
    def explicit(row):
        return (bool(row.get('require_qualified_front') or row.get('front_required'))
                or any(row.get(key) for key in ('front_target_entity_id','front_target','facing_target_entity_id')))
    scoped=[row for key in ('furniture','entities') for row in request.get(key,[])
            if eid is not None and row.get('entity_id')==eid]
    task_direction=any(
        (eid is not None and (task.get('entity_id')==eid or task.get('subject')==eid
                             or task.get('subject_entity_id')==eid
                             or eid in task.get('entity_ids',[])) and explicit(task))
        or has_facing_relation({'relations':[task,*task.get('relations',[])]},entity)
        for task in request.get('tasks',[]))
    return (explicit(request) or explicit(entity) or any(explicit(row) for row in scoped)
            or any(entity.get(key) in DIRECTIONAL_ROLES
                   for key in ('role','category','binding_semantic_key','layout_slot_id',
                               'furnishing_function','procedural_kind'))
            or has_facing_relation(request, entity) or task_direction)


def direction_optional(request, entity):
    """No semantic front is needed when the shared requirement policy says so.

    This is a requirement policy, not a symmetry or front verification claim.
    Prepared source coordinates, units and identity remain mandatory.
    """
    return not requires_qualified_front(request,entity)
