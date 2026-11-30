"""Soft anchors for the explicit three-bedroom plan; no asset/fit certificate.

Call furnished_anchors AFTER native_request and preferred_task_anchors. Entity
IDs/functions from the quantity inventory survive public-to-native room mapping.
This module creates no entities, fixes no poses and changes no native gates.
"""
from __future__ import annotations

import copy

from task_scene_setup import residential_plan, ROOM_MAP


REVISION = 'rhg.full-furnishing-anchors.v1'
_CATEGORY_FUNCTION = {
    'bed':'sleeping', 'wardrobe':'clothing_storage', 'nightstand':'bedside_surface',
    'desk':'work_surface', 'armchair':'additional_seating',
    'side_table':'occasional_surface', 'bookcase':'reading_storage',
    'rug':'floor_softening', 'kitchen_counter':'worktop',
    'upper_cabinet':'overhead_storage', 'range_hood':'extraction',
    'vanity':'wash_storage', 'mirror':'grooming_mirror', 'cabinet':'utility_storage',
}


def _wardrobe_wall_run(floor_plan, room, rid):
    """Soft source-size context from existing shell openings; no pose authority."""
    x0,y0,x1,y1=room['bounds_m']
    inset=float(floor_plan.get('wall_thickness_m',.2))/2
    lo,hi=x0+inset,x1-inset
    windows=[]
    for w in floor_plan.get('windows',[]):
        if w.get('room_id')!=rid or w.get('wall_orientation')!='H':continue
        span=w.get('window_interval_m')
        if span:windows.append((-(span[1]-span[0]),'N' if w['wall_line_m']>(y0+y1)/2 else 'S',str(w.get('window_id',''))))
    side=('S' if min(windows)[1]=='N' else 'N') if windows else 'N'
    wall=y1 if side=='N' else y0
    cuts=[]
    for row in list(floor_plan.get('doors',[]))+[r for r in floor_plan.get('topology_adjacencies',[]) if r.get('open_connection')]+list(floor_plan.get('windows',[])):
        belongs=(row.get('room_id')==rid or rid in row.get('room_ids',[]))
        if not belongs or row.get('wall_orientation')!='H' or abs(row.get('wall_line_m',float('inf'))-wall)>.035:continue
        span=row.get('door_interval_m') or row.get('open_interval_m') or row.get('overlap_interval_m') or row.get('window_interval_m')
        if span and span[1]>=lo and span[0]<=hi:cuts.append((max(lo,span[0]-.05),min(hi,span[1]+.05)))
    west=max(0.,min((a for a,b in cuts),default=hi)-lo)
    east=max(0.,hi-max((b for a,b in cuts),default=lo))
    return dict(wall_side=side,preferred_corner='W' if west>=east else 'E',
        available_width_m=max(west,east),corner_run_widths_m=dict(W=west,E=east),
        opening_margin_m=.05,authority='soft_source_size_preference_only',
        basis='existing_shell_openings_and_opposite_widest_north_south_window')


def furnished_anchors(request, floor_plan=None):
    """Deep-copy a native request and order poses by residential function.

    Inputs must describe residential_plan()'s unchanged shell. Preferred yaw is
    the native contract yaw, not a preconverted source-mesh rotation. Native
    search retains its original node/time caps and all source/geometry gates.
    """
    result = copy.deepcopy(request)
    entities = result.get('entities', [])
    ids = [e['entity_id'] for e in entities]
    if len(ids) != len(set(ids)):
        raise ValueError('duplicate furnishing entity_id')
    by_id = {e['entity_id']:e for e in entities}
    plan = ({r['room_id']:r for r in floor_plan.get('rooms', [])}
            if isinstance(floor_plan, dict) else
            {r['room_id']:r for r in residential_plan()['rooms']})
    reference_plan = {r['room_id']:r for r in residential_plan()['rooms']}
    inventory = result.get('constraints', {}).get('furnishing', {}).get('quantity_program', {})
    functions = {eid:row['function'] for row in inventory.get('requirements', [])
                 for eid in row.get('entity_ids', [])}
    groups = {}
    unhandled = []
    conflicts = []
    anchored = []

    def room_id(e):
        return ROOM_MAP.get(e['room_id'], e['room_id'])

    for e in entities:
        rid = room_id(e)
        if rid not in plan:
            unhandled.append(e['entity_id'])
            continue
        category = e.get('category', e['role'])
        function = e.get('furnishing_function') or functions.get(e['entity_id'])
        if not function:
            function = _CATEGORY_FUNCTION.get(category)
            if category == 'dining_table':
                function = 'outdoor_surface' if rid == 'balcony' else 'dining_surface'
            if category == 'dining_chair':
                function = ('desk_seating' if rid in ('master','guest','bedroom_3') else
                            'outdoor_seating' if rid == 'balcony' else 'dining_seating')
            if category == 'lamp' and rid in ('master','guest','bedroom_3'):
                function = 'bedside_lighting'
            if category == 'plant':
                function = 'outdoor_greenery' if rid == 'balcony' else 'greenery'
        if function:
            groups.setdefault((rid,function), []).append(e)

    def rows(rid, function):
        return groups.get((rid,function), [])

    def anchor(e, xy, yaw=0., wall=None, *, absolute=False):
        rid = room_id(e)
        if not absolute and floor_plan and rid in plan and rid in reference_plan:
            rx0, ry0, rx1, ry1 = reference_plan[rid]['bounds_m']
            x0, y0, x1, y1 = plan[rid]['bounds_m']
            px = (xy[0] - rx0) / (rx1 - rx0)
            py = (xy[1] - ry0) / (ry1 - ry0)
            xy = [x0 + px * (x1 - x0), y0 + py * (y1 - y0)]
        e['preferred_center_xy_m'] = list(xy)
        e['preferred_yaw_deg'] = float(yaw)
        if wall:
            e['wall_anchor'] = wall
        anchored.append(e['entity_id'])

    def target(e, parent):
        old = e.get('front_target_entity_id')
        if old and old not in (parent['entity_id'], 'dining_table'):
            conflicts.append(dict(entity_id=e['entity_id'],field='front_target_entity_id',
                                  declared=old,required=parent['entity_id']))
            return
        from furnishing_fulfillment import set_automatic_front_target
        set_automatic_front_target(e,parent['entity_id'])

    def support(e, parent):
        declared = {e[k] for k in ('supported_by_entity_id','support_entity_id') if e.get(k)}
        if declared and declared != {parent['entity_id']}:
            conflicts.append(dict(entity_id=e['entity_id'],field='support_parent',
                                  declared=sorted(declared),required=parent['entity_id']))
            return False
        e['supported_by_entity_id'] = parent['entity_id']
        return True

    adaptive_config=result.get('search', {}).get('residential_soft_layout') or {}
    adaptive = bool(adaptive_config.get('enabled', True) and adaptive_config.get('adaptive_relations'))
    from engine.source.scripts.internal.scene_generation.real_assets.bathroom_relations import validate_config as validate_bathroom, active as bathroom_active
    bathroom_config=validate_bathroom(adaptive_config.get('bathroom'))
    for e in entities:e.pop('_bathroom_layout',None)
    if adaptive_config.get('enabled',True) and bathroom_config is not None:
        actual_plan=floor_plan if floor_plan else residential_plan()
        for e in entities:
            if bathroom_active(actual_plan,room_id(e),bathroom_config):
                e['_bathroom_layout']=copy.deepcopy(bathroom_config)
    if adaptive:
        for e in entities:
            e['_adaptive_relations'] = True
    # A north headboard leaves the south door approach and central bed-foot
    # circulation free. Native source sizes determine exact bedside positions.
    bedroom_ids = [rid for rid, room in plan.items()
                   if 'bedroom' in str(room.get('room_type', ''))]
    if adaptive:
        for rid in bedroom_ids:
            if isinstance(floor_plan,dict):
                context=_wardrobe_wall_run(floor_plan,plan[rid],rid)
                for e in rows(rid,'clothing_storage'):
                    e['wardrobe_wall_run_context']=copy.deepcopy(context)
            beds=rows(rid,'sleeping');tables=rows(rid,'bedside_surface')
            if beds:
                beds[0].setdefault('layout_relation','headboard_against_wall_not_access_side')
                for e in tables[:2]:
                    target(e,beds[0])
                    e.setdefault('layout_relation','nightstand_back_flush_with_bed_head_wall')
            desks=rows(rid,'work_surface')
            if desks:
                for e in rows(rid,'desk_seating')[:1]:target(e,desks[0])
            for e,parent in zip(rows(rid,'bedside_lighting'),tables):
                if support(e,parent):
                    e['layout_relation']='on_top'
                    e['procedural_kind']='bedside_lamp'
    for rid in ([] if adaptive else bedroom_ids):
        x0,y0,x1,y1 = plan[rid]['bounds_m']
        cx = (x0+x1)/2
        beds = rows(rid,'sleeping')
        if beds:
            bed = beds[0]
            anchor(bed,[cx,y1-1.105],0.,'N',absolute=True)
            bed['layout_relation'] = 'headboard_against_wall_not_access_side'
            for index,e in enumerate(rows(rid,'bedside_surface')[:2]):
                anchor(e,[cx+(-.99 if index==0 else .99),y1-.305],180.,'N',absolute=True)
                from furnishing_fulfillment import set_automatic_front_target
                set_automatic_front_target(e,bed['entity_id'])
                e['layout_relation'] = 'nightstand_back_flush_with_bed_head_wall'
        desks = rows(rid,'work_surface')
        for e in desks[:1]:
            anchor(e,[x0+.405,y0+1.45],270.,'W',absolute=True)
        for e in rows(rid,'desk_seating')[:1]:
            anchor(e,[x0+1.05,y0+1.45],90.,absolute=True)
            if desks:target(e,desks[0])
        for e in rows(rid,'clothing_storage')[:1]:
            anchor(e,[x1-.36,y0+1.45],90.,'E',absolute=True)
        tables = rows(rid,'bedside_surface')
        for index,e in enumerate(rows(rid,'bedside_lighting')):
            if index >= len(tables):continue
            parent = tables[index]
            if support(e,parent):
                e['layout_relation'] = 'on_top'
                e['procedural_kind'] = 'bedside_lamp'
                anchor(e,parent.get('preferred_center_xy_m',[cx,y1-.305]),180.,absolute=True)

    # Keep task reservations and source-qualified support authoritative. The
    # coffee preference samples the narrow feasible band missed by the grid;
    # rotating the sofa rug keeps its measured edge clear of the G1 dock.
    if not adaptive and 'coffee_table' in by_id and room_id(by_id['coffee_table']) == 'living':
        anchor(by_id['coffee_table'],[3.9,3.37],0.)
    living = {
        'additional_seating': [([6.4,3.8],90.,'E'),([6.4,2.35],90.,'E')],
        'occasional_surface': [([7.35,3.8],0.,None),([7.35,2.35],0.,None)],
        'reading_storage': [([.36,2.9],270.,'W')],
        'greenery': [([1.0,3.8],0.,None),([7.35,4.4],0.,None)],
        'floor_softening': [([3.9,4.5],90.,None)],
    }
    for function,poses in ({} if adaptive else living).items():
        for e,(xy,yaw,wall) in zip(rows('living',function),poses):
            anchor(e,xy,yaw,wall)
    # The admitted lamp family is a table lamp. Give it a real support surface.
    side_tables = rows('living','occasional_surface')
    for e in entities:
        if e['entity_id'] == 'lamp' and room_id(e) == 'living' and side_tables:
            if support(e,side_tables[0]):
                e['support_relation'] = 'on_top'
                e['layout_relation'] = 'on_top'
                e['procedural_kind'] = 'bedside_lamp'
                anchor(e,side_tables[0].get('preferred_center_xy_m', side_tables[0].get('center_xy_m',[0,0])),absolute=True)
    # No artificial rug support: native augment adds under_center(sofa), and
    # measured floor-cover/contact/body gates alone decide whether it can fit.

    # Four seats occupy all four table edges. Native specialized_points uses
    # source extents and a 4 cm gap, so these centers are ordering hints only.
    for rid in plan:
        for table in rows(rid,'dining_surface')[:1]:
            x0,y0,x1,y1 = plan[rid]['bounds_m']
            cx,cy = (x0+x1)/2,(y0+y1)/2
            anchor(table,[cx,cy],absolute=True)
            poses = [([cx,cy-.70],0.),([cx,cy+.70],180.),
                     ([cx-.95,cy],270.),([cx+.95,cy],90.)]
            for e,(xy,yaw) in zip(rows(rid,'dining_seating'),poses):
                anchor(e,xy,yaw,absolute=True);target(e,table)

    # Two opposing counter runs leave the middle aisle and north opening free.
    counters = rows('kitchen','worktop')
    for e,(xy,yaw,wall) in zip(counters,[([.505,-1.9],270.,'W'),([3.695,-1.9],90.,'E')]):
        anchor(e,xy,yaw,wall)
    # A semantic label is insufficient installation evidence. In particular a
    # ceiling hood cannot acquire the native WALL hood contract from this API.
    # Keep caller-provided contracts intact; expose all unresolved installations
    # for the controller to gate before running native search.
    for e in rows('kitchen','cold_storage')[:1]:
        anchor(e,[2.1,-3.75],0.,'S')

    for e in rows('bath','utility_storage')[:1]:
        anchor(e,[5.8,-2.85],0.,'S')

    tables = rows('balcony','outdoor_surface')
    for e in tables[:1]:anchor(e,[8.8,-1.35])
    for e,(xy,yaw) in zip(rows('balcony','outdoor_seating'),[([7.85,-1.35],270.),([9.75,-1.35],90.)]):
        anchor(e,xy,yaw)
        if tables:target(e,tables[0])
    for e,xy in zip(rows('balcony','outdoor_greenery'),[[7.8,-1.8],[12.5,-1.7]]):
        anchor(e,xy)

    installation_blockers = [dict(entity_id=e['entity_id'],
        reason=('washroom_storage_subtype_and_installation_unverified' if e.get('category')=='vanity'
                else 'source_mount_type_and_native_installation_unverified'))
        for e in entities if e.get('category') in ('upper_cabinet','range_hood','mirror','vanity')]
    result['furnishing_layout'] = dict(schema=REVISION,anchor_authority='soft_ordering_only',
        shell_plan_id=residential_plan()['plan_id'],anchored_entity_ids=sorted(set(anchored)),
        unhandled_entity_ids=unhandled,conflicts=conflicts,installation_blockers=installation_blockers,
        pending_native_gates=['source_semantics_and_native_dimensions','solid_collision_admission',
            'measured_wall_installation_and_window_clearance','floor_cover_requires_measured_source',
            'all_room_joint_search_with_unchanged_caps','saved_mesh_contacts_and_collisions',
            'g1_corridor_dock_and_manipulation_clearance'],
        layout_qualified=False,whole_house_accepted=False)
    return result
