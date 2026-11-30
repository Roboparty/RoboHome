"""Connect public furnishing programs to the actual native shell and request."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil

from task_scene_setup import ROOM_MAP


def declare_shell_relations(source, destination, request, runtime):
    """Annotate a fresh copy of the original empty shell before projection.

    Native assembly validates the original template's empty entity inventory
    against its saved Blender shell marker. An already projected entity list
    cannot replace that source, even when it uses the same physical blend.
    """
    source, destination = Path(source), Path(destination)
    path = source / 'composition_manifest.runtime.json'
    manifest = json.loads(path.read_text())
    report = json.loads((source / 'blender_report.json').read_text())
    if (manifest.get('entities') != [] or report.get('baseline_mode') != 'layout_shell_v1'
            or report.get('passed') is not True or report.get('layout_entity_ids') != []
            or any(report.get(k) != 0 for k in
                   ('input_entity_count','imported_count','failed_count','layout_entity_count'))):
        raise ValueError('Declared relation source must retain the original empty shell contract')
    relations = copy.deepcopy(request.get('relations', []))
    if 'relations' in manifest and manifest['relations'] != relations:
        raise ValueError('Source shell already declares different relations')
    shutil.copytree(source, destination)
    manifest['relations'] = relations
    # Keep the frozen geometry/readback fingerprint unchanged. Purpose is
    # appearance intent consumed by the later material-selection stage.
    manifest['room_purposes']={**copy.deepcopy(manifest.get('room_purposes',{})),
                              **copy.deepcopy(request.get('room_purposes',{}))}
    path = destination / 'composition_manifest.runtime.json'
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    result = copy.deepcopy(runtime)
    result['baseline_root'] = str(destination.parent)
    return result


def apply_asset_plan(request, plan):
    result = copy.deepcopy(request)
    ids = {e['entity_id'] for e in result['entities']}
    if not isinstance(plan,dict) or set(plan) - ids:
        raise ValueError('Asset plan must reference existing requested entities')
    rules = {rule['entity_id']:rule for rule in result.get('furniture',[])}
    for eid, assets in plan.items():
        if not isinstance(assets,list) or not assets or any(not isinstance(a,str) or not a for a in assets):
            raise ValueError('Asset plan requires a nonempty asset ID list')
        rule = rules.setdefault(eid,dict(entity_id=eid))
        original = {rule['asset_id']} if rule.get('asset_id') else set(rule.get('candidate_asset_ids',[]))
        selected = sorted(set(assets) & original if original else set(assets))
        if not selected:
            raise ValueError('Asset plan has no intersection with existing pins: '+eid)
        rule['candidate_asset_ids'] = selected
    result['furniture'] = list(rules.values())
    return result


def defer_unverified_installations(spec, *, defer_utility_storage=False):
    result = copy.deepcopy(spec)
    deferred = []
    retained = []
    for entity in result['entities']:
        utility = defer_utility_storage and entity.get('furnishing_function') == 'utility_storage'
        if entity.get('furnishing_program') == 'rhg.full-furnishing-program.v1' and (utility or entity['category'] in {'upper_cabinet','range_hood','mirror','vanity'}):
            reason = ('no_functionally_qualified_solid_utility_cabinet_in_tested_pool'
                      if utility else 'washroom_vanity_candidates_are_worktables_not_verified_washroom_storage'
                      if entity['category'] == 'vanity' else
                      'source_mount_type_and_actual_installation_have_not_been_verified')
            deferred.append(dict(entity=entity,reason=reason,status='deferred_asset_installation_requirement'))
        else:
            retained.append(entity)
    result['entities'] = retained
    result.setdefault('constraints', {})['complete_home_accepted'] = False
    result['constraints'].setdefault('deferred_requirements', []).extend(copy.deepcopy(deferred))
    return result, deferred


def shell_room_inventory(shell):
    """Public IDs for the selected rooms, before text creates any furniture.

    Room types may repeat; physical room IDs must not. Keep the parser's
    conventional room priority so a generic item does not bind to whichever
    hallway happens to be first in the native manifest.
    """
    public_ids = {value:key for key,value in ROOM_MAP.items()}
    order = {kind:index for index,kind in enumerate((
        'living_room','kitchen','dining_room','bedroom','bathroom','study','hallway','balcony'))}
    rooms = []
    for room in shell['floor_plan']['rooms']:
        kind = room['room_type']
        rooms.append(dict(room_id=public_ids.get(room['room_id'], room['room_id']),
                          room_type='bedroom' if 'bedroom' in kind else kind))
    if len({room['room_id'] for room in rooms}) != len(rooms):
        raise ValueError('Native shell has duplicate public room IDs')
    def priority(room):
        rid = room['room_id']
        number = rid[len('bedroom_'):] if rid.startswith('bedroom_') else ''
        return order.get(room['room_type'],len(order)), int(number) if number.isdigit() else 0, rid
    return sorted(rooms,key=priority)


def align_to_shell(spec, shell):
    result = copy.deepcopy(spec)
    public_ids = {value:key for key,value in ROOM_MAP.items()}
    rooms = []
    authored={ROOM_MAP.get(r['room_id'],r['room_id']):r for r in spec.get('rooms',[])}
    for room in shell['floor_plan']['rooms']:
        row = copy.deepcopy(room)
        for key in ('room_purpose','purpose','intended_use','purpose_explicit','wall_material_id'):
            if key in authored.get(room['room_id'],{}):
                row[key]=copy.deepcopy(authored[room['room_id']][key])
        row['room_id'] = public_ids.get(row['room_id'], row['room_id'])
        if 'bedroom' in row['room_type']:
            row['room_type'] = 'bedroom'
        x0,y0,x1,y1 = row['bounds_m']
        row['dimensions_m'] = [x1-x0,y1-y0,shell['floor_plan'].get('wall_height_m',3.)]
        rooms.append(row)
    result['rooms'] = rooms
    # Native topology owns wall-thickness-separated door/opening geometry.
    # The text parser's edge-adjacency doors describe its nominal floorplan.
    result.setdefault('constraints', {})['input_room_connections'] = copy.deepcopy(result.get('connections', []))
    result['connections'] = []
    room_ids = {room['room_id'] for room in rooms}
    for entity in result['entities']:
        if entity['room_id'] == 'kitchen' and entity['category'] in {'dining_table','dining_chair'} and 'dining' in room_ids:
            entity['room_id'] = 'dining'
    if any(entity['room_id'] not in room_ids for entity in result['entities']):
        raise ValueError('Input inventory references a room absent from the native shell')
    return result


def restore_furnishing_fields(request, spec):
    """Retain explicit native functional bindings omitted by the generic compiler."""
    result = copy.deepcopy(request)
    public = {entity['entity_id']:entity for entity in spec['entities']}
    purpose_keys=('room_purpose','room_purpose_source','purpose','intended_use','purpose_explicit','wall_material_id')
    result['room_purposes']={ROOM_MAP.get(room['room_id'],room['room_id']):
        {key:copy.deepcopy(room[key]) for key in purpose_keys if key in room}
        for room in spec.get('rooms',[])}
    keys = ('procedural_kind','furnishing_function','furnishing_program',
            'furnishing_installation','front_target_entity_id','wall_anchor',
            'layout_relation','support_relation','support_entity_id',
            'supported_by_entity_id','layout_kind','layout_slot_id')
    for entity in result['entities']:
        source = public[entity['entity_id']]
        for key in keys:
            if key in source:
                entity[key] = copy.deepcopy(source[key])
    from installation_contracts import attachment_intent
    for entity in result['entities']:
        intent = attachment_intent(entity, result['entities'])
        if intent is not None:
            entity['attachment_intent'] = intent
            entity.setdefault('layout_kind', intent['layout_kind'])
            entity['parent'] = intent['parent']
            entity['attachment_status'] = intent['status']
            if intent['parent'] is not None:
                relation = dict(kind=intent['relation'], subject=entity['entity_id'],
                                object=intent['parent'], source='attachment_relations')
                relations = result.setdefault('relations', [])
                if not any(all(r.get(k) == relation[k] for k in ('kind','subject','object'))
                           for r in relations):
                    relations.append(relation)
                    result.setdefault('automatic_furnishing_relations', []).append(copy.deepcopy(relation))
                if intent['relation'] == 'above':
                    alignment = dict(kind='aligned_front', subject=entity['entity_id'],
                                     object=intent['parent'], source='attachment_relations')
                    if alignment not in relations:
                        relations.append(alignment)
                        result.setdefault('automatic_furnishing_relations', []).append(copy.deepcopy(alignment))
    return result
