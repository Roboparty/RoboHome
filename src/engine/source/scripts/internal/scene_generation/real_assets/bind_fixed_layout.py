"""Bind delivered layout slots to real sources without running layout generation."""
from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[6]))
import rhg_paths

import copy
import ast
import fcntl
import hashlib
import importlib.util
import json
import math
import os
import re
import sqlite3
import struct
import sys
from pathlib import Path
from asset_selection import seeded_weighted_order, stable_identity
from usage_ledger import read_counts
from source_probe_contract import DependencyHashMemo
from source_support import (explicit_wall_mount, support_mode, support_geometry_prepared,
                            surface_fit, selection_order)
from unified_asset_catalog import enabled as asset_activation_enabled
from semantic_eligibility import bed_source_reason, cooktop_source_reason, candidate_suitability

_SOURCE_HASH_MEMO = DependencyHashMemo()
MINIMUM_DESK_HEIGHT_M = .60

COUNTER_COMPONENT_SHA256 = '54cb9e726301972d2cbb45b2cb887abccda7503cd42c765c2f5d959b833c8bcd'


def prepare_counter_geometry_variants(candidates, entities):
    result = []
    counter = next((e for e in entities if semantic_key(e) == 'kitchen_counter'), None)
    sink = next((e for e in entities if semantic_key(e) == 'kitchen_sink'), None)
    for source in candidates:
        candidate = copy.deepcopy(source)
        provenance = candidate.get('source_component_provenance') or {}
        aperture = provenance.get('source_aperture_center_xy_m')
        if not counter or not sink or (sink.get('supported_by_entity_id') or sink.get('support_entity_id')) != counter['entity_id'] or not aperture or provenance.get('wrapper_sha256') != COUNTER_COMPONENT_SHA256 or sha256(candidate['canonical_path']) != COUNTER_COMPONENT_SHA256:
            result.append(candidate)
            continue
        if candidate.get('canonical_front_axis') != '+Y':
            raise ValueError('verified counter reflection must preserve native +Y front')
        candidate['canonical_transform'] = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
        slot = list(counter['dimensions_m'])
        slot[0] += .40
        slot[1] += .16
        scale, _ = uniform_fit(candidate['dimensions_m'],slot)
        yaw = math.radians(asset_yaw(counter.get('contract_yaw_deg',counter['yaw_deg']),'+Y'))
        target = [sink['center_xy_m'][i]-counter['center_xy_m'][i] for i in range(2)]
        def correction(sign):
            x,y = sign*aperture[0]*scale,aperture[1]*scale
            return math.hypot(math.cos(yaw)*x-math.sin(yaw)*y-target[0],math.sin(yaw)*x+math.cos(yaw)*y-target[1])
        native, reflected = correction(1),correction(-1)
        reflect = native > .40 and reflected <= .40
        if reflect:
            candidate['canonical_transform'][0] = -1
        candidate['source_geometry_variant'] = {'kind':'counter_long_axis_reflection' if reflect else 'counter_native', 'source_wrapper_sha256':COUNTER_COMPONENT_SHA256, 'matrix':list(candidate['canonical_transform']), 'front_preserved':'+Y', 'native_aperture_correction_m':native, 'predicted_aperture_correction_m':reflected if reflect else native, 'reason':'baseline_sink_relative_position_and_certified_source_aperture'}
        result.append(candidate)
    return result


def semantic_key(entity):
    # Final binding removes procedural hints; its measured source role survives.
    bound = entity.get('binding_semantic_key')
    if (isinstance(bound, str) and bound in ALIASES and entity.get('asset_sha256')
            and entity.get('source_dimensions_m') == entity.get('dimensions_m')
            and source_semantic_match(bound, entity)):
        return bound
    text = ' '.join(str(entity.get(k, '')) for k in ('procedural_kind', 'layout_slot_id', 'asset_pool_key', 'entity_id')).lower()
    if entity['role'] == 'sink' and 'kitchen' in text:
        return 'kitchen_sink'
    if entity['role'] == 'oven' and 'cooktop' in text:
        return 'cooktop'
    for token, key in [('dining_plate', 'plate'), ('bath_counter_bottle', 'bottle'), ('small_bowl', 'bowl'), ('counter_bowl', 'bowl'), ('upper', 'upper_cabinet'), ('kitchen_counter', 'kitchen_counter'), ('bookcase', 'bookcase'), ('vanity', 'vanity'), ('media_console', 'media_console')]:
        if token in text:
            return key
    return entity['role']


def supported_surface_prop(entity):
    return support_mode(entity) == 'surface'


ALIASES = {
    'plate': ('plate', 'dish'), 'bowl': ('bowl',), 'bottle': ('bottle',),
    'cup': ('cup', 'mug'), 'upper_cabinet': ('upper cabinet', 'wall cabinet', 'wallcupboard', 'cabinet002', 'topcabinet'),
    'kitchen_counter': ('kitchen cabinet', 'counter', 'cupboard', 'cabinet001', 'cabinet'),
    'bookcase': ('bookcase', 'bookshelf'), 'vanity': ('vanity', 'dressing table', 'desk'),
    'media_console': ('tv cabinet', 'tvcabinet', 'tv stand', 'media console'),
    'rug': ('rug', 'carpet'), 'range_hood': ('hood', 'extractor'),
    'shower': ('shower', 'showerhead'), 'armchair': ('armchair', 'arm chair', 'lounge chair'),
    'dining_chair': ('chair',),
    'dining_table': ('dining table', 'dinner table', 'wooden table'),
    'coffee_table': ('coffee table', 'tea table', 'teatable', 'smalltable', 'bigtable'),
    'side_table': ('side table', 'bedside', 'nightstand', 'end table'),
    'refrigerator': ('refrigerator', 'fridge'), 'television': ('television', 'tv panel', 'model_tv', ' tv '),
    'oven': ('stove', 'cooktop', 'hob', 'oven'), 'sink': ('sink', 'basin'),
    'kitchen_sink': ('kitchen sink', 'sink054', 'kitchenroom sink', 'kitchenwithparlor sink'),
    'cooktop': ('cooktop', 'stovetop', 'stovetop012', 'hob'),
    'plant': ('plant', 'flowerpot', 'flowers'), 'lamp': ('lamp',),
    'bed': ('bed',), 'wardrobe': ('wardrobe', 'closet', 'armoire'),
    'sofa': ('sofa', 'couch'), 'toilet': ('toilet', 'closestool'),
    'desk': ('desk', 'writing table'), 'mirror': ('mirror',), 'book': ('book',), 'vase': ('vase',),
    'cabinet': ('cabinet', 'cupboard', 'console'),
}


def classified_source_category(candidate):
    """Identify explicit compound object categories before matching modifiers."""
    category = ' '.join(str(candidate.get(name) or '') for name in
                        ('category','normalized_category','display_name')).lower().replace('_',' ')
    for name, pattern in (
        ('lamp',r'\blamps?\b|\blighting\b'),
        ('armchair',r'\barm\s*chairs?\b|\blounge\s+chairs?\b'),
        ('chair',r'\bchairs?\b|\bstools?\b'),
        ('bookcase',r'\bbookshel(?:f|ves)\b|\bbookcases?\b'),
        ('sink',r'\bsinks?\b|\bwashbasins?\b'),
    ):
        if re.search(pattern,category):
            return name
    return None


def annotation_role_decision(key, candidate):
    contract = candidate.get('annotation_role_contract') or {}
    if not contract.get('source_version_verified'):
        return None
    if contract.get('conflict'):
        return False
    roles = contract.get('roles') or []
    return key in roles if roles else None


def source_semantic_match(key, candidate):
    if key in ('cooktop', 'stove') and cooktop_source_reason(candidate):
        return False
    if key == 'bed' and bed_source_reason(candidate):
        return False
    classified = classified_source_category(candidate)
    compatible = {'lamp':{'lamp'},'armchair':{'armchair'},'chair':{'dining_chair'},'bookcase':{'bookcase','cabinet'},
                  'sink':{'sink','kitchen_sink'}}
    if classified and key not in compatible[classified]:
        return False
    text = ' ' + ' '.join(str(candidate.get(k, '')) for k in ('category', 'normalized_category', 'display_name', 'asset_id')).lower().replace('_', ' ') + ' '
    if key == 'upper_cabinet' and any(t in text for t in ('floor cabinet', 'base cabinet', 'cabinet001')):
        return False
    if key == 'kitchen_counter' and any(t in text for t in ('upper cabinet', 'wall cabinet', 'cabinet002')):
        return False
    if key == 'kitchen_counter' and any(t in text for t in ('sink', 'basin', 'media console', 'tv stand', 'tvcabinet', 'wardrobe', 'bathroom')):
        return False
    if key == 'bed' and any(t in text for t in ('bedside', 'bed sheet', 'bedcover')):
        return False
    if key == 'vase' and any(t in text for t in ('bowl', 'dishware', 'flowerpot')):
        return False
    if key == 'kitchen_sink' and any(t in text for t in ('bathroom', 'bath sink', 'vanity')):
        return False
    if key == 'dining_chair' and any(t in text for t in ('bar chair', 'bar stool', 'barchair', 'barstool', 'office chair', 'desk chair', 'gaming chair', 'wheelchair')):
        return False
    if key == 'armchair' and any(t in text for t in ('dining chair', 'dining_chair', 'bar chair', 'bar stool', 'barchair', 'barstool', 'office chair', 'desk chair', 'gaming chair', 'wheelchair', 'stool')):
        return False
    return any(re.search(r'(?<![a-z0-9])' + re.escape(term.replace('_', ' ').strip()) + r'(?![a-z0-9])', text) for term in ALIASES.get(key, (key.replace('_', ' '),)))


def semantic_match(key, candidate):
    if key in ('cooktop', 'stove') and cooktop_source_reason(candidate):
        return False
    if key == 'bed' and bed_source_reason(candidate):
        return False
    if candidate.get('catalog_schema') == 'rhg.unified_asset_catalog.v1':
        return key in candidate.get('catalog_roles', [])
    annotated = annotation_role_decision(key,candidate)
    if annotated is None:
        generated=candidate.get('annotation_roles') or []
        if generated and (key in generated or (key=='dining_chair' and 'chair' in generated)):
            classified=classified_source_category(candidate)
            compatible={'lamp':{'lamp'},'armchair':{'armchair'},'chair':{'dining_chair'},'bookcase':{'bookcase','cabinet'},'sink':{'sink','kitchen_sink'}}
            return not classified or key in compatible[classified]
        return source_semantic_match(key,candidate)
    classified = classified_source_category(candidate)
    compatible = {'lamp':{'lamp'},'armchair':{'armchair'},'chair':{'dining_chair'},'bookcase':{'bookcase','cabinet'},
                  'sink':{'sink','kitchen_sink'}}
    return annotated and (not classified or key in compatible[classified])


def validate_bound_semantics(entities, request=None):
    if isinstance(entities,dict):
        entities = entities.get('entities',[])
    slots = []
    for entity in entities:
        key = entity.get('binding_semantic_key') or semantic_key(entity)
        evidence = {name:entity.get(name) for name in ('category','normalized_category','display_name','asset_id','annotation_role_contract','annotation_roles','annotation_status')}
        reason = candidate_suitability(dict(entity,binding_semantic_key=key),entity,request or {})
        passed = semantic_match(key,entity) and reason is None
        evidence['source_semantic_evidence'] = entity.get('source_semantic_evidence') or (entity.get('style_attribute_consumption') or {}).get('source_semantic_evidence')
        classified = classified_source_category(entity)
        slots.append({'entity_id':entity.get('entity_id'),'role':entity.get('role'),'semantic_key':key,
                      'classified_category':classified or (key if passed else 'unclassified'),
                      'classification_basis':('original_source_semantics_and_binding_request' if key == 'bed' and evidence.get('source_semantic_evidence')
                                              else 'source_bound_annotation_role' if annotation_role_decision(key,entity) is not None
                                              else 'explicit_source_category' if classified else 'source_category_name_alias'),
                      'evidence':evidence,'passed':passed,
                      'errors':[] if passed else [reason or 'source_category_incompatible_with_binding_semantic_key']})
    failed = [slot for slot in slots if not slot['passed']]
    return {'schema':'rhg.semantic_binding_audit.v1','passed':bool(slots) and not failed,
            'entity_count':len(slots),'failed_count':len(failed),'slots':slots,
            'errors':[{'entity_id':slot['entity_id'],'semantic_key':slot['semantic_key'],'classified_category':slot['classified_category']} for slot in failed]}


def validate_bound_functional_dimensions(entities):
    if isinstance(entities,dict):
        entities = entities.get('entities',[])
    slots = []
    for entity in entities:
        key = entity.get('binding_semantic_key') or semantic_key(entity)
        if key not in ('desk','vanity'):
            continue
        actual = None
        try:
            actual = float(entity['dimensions_m'][2])
            if not math.isfinite(actual):
                actual = None
        except (KeyError,IndexError,TypeError,ValueError):
            pass
        passed = actual is not None and actual >= MINIMUM_DESK_HEIGHT_M
        slots.append({'entity_id':entity.get('entity_id'),'semantic_key':key,'actual_height_m':actual,
                      'minimum_height_m':MINIMUM_DESK_HEIGHT_M,'passed':passed,
                      'errors':[] if passed else ['actual_bound_desktop_height_below_minimum_or_invalid']})
    failed = [slot for slot in slots if not slot['passed']]
    return {'schema':'rhg.functional_dimension_audit.v1','scope':['desk','vanity'],
            'dimension_authority':'final_bound_dimensions_m','passed':not failed,
            'checked_count':len(slots),'failed_count':len(failed),'slots':slots,
            'errors':[slot for slot in failed]}


def asset_yaw(contract_yaw, axis):
    angle = {'+X': 0, '+Y': 90, '-X': 180, '-Y': -90}[axis.upper()]
    return (float(contract_yaw) + 90 - angle + 180) % 360 - 180


def uniform_fit(source, slot):
    if any(float(v) <= 0 for v in (*source, *slot)):
        raise ValueError('nonpositive asset dimensions')
    scale = min(float(t) / float(s) for s, t in zip(source, slot))
    return scale, [float(v) * scale for v in source]


class CandidateSelectionError(ValueError):
    def __init__(self,entity,key,rejections):
        super().__init__(f"no real candidate for {entity['entity_id']} ({key})")
        self.entity,self.semantic_key,self.rejections = entity,key,rejections


def _verified_counter_component(candidate):
    """Return true only for the pinned, sink-free cabinet component.

    The explicit candidate loader already validates the referenced source files;
    these checks keep the functional counter gate narrow when candidates are
    replayed from a snapshot.
    """
    if candidate.get('native_kitchen_pair'):
        from native_kitchen_contract import certificate
        return candidate['native_kitchen_pair']['role']=='parent' and certificate(candidate) is not None
    provenance = candidate.get('source_component_provenance') or {}
    aperture = provenance.get('source_aperture_measurement_evidence') or {}
    return bool(
        provenance.get('wrapper_sha256') == COUNTER_COMPONENT_SHA256
        and candidate.get('asset_sha256') == COUNTER_COMPONENT_SHA256
        and candidate.get('runtime_sha256') == COUNTER_COMPONENT_SHA256
        and provenance.get('original_geometry_preserved') is True
        and provenance.get('original_material_bindings_preserved') is True
        and aperture.get('source_sha256') == COUNTER_COMPONENT_SHA256
        and not candidate.get('probe_rejected')
        and candidate.get('runtime_material_fidelity_unverified') is not True
    )


def _counter_requires_verified_component(entity, support_entities):
    if semantic_key(entity) != 'kitchen_counter':
        return False
    entity_id = entity.get('entity_id')
    return any(
        (child.get('supported_by_entity_id') or child.get('support_entity_id')) == entity_id
        and child.get('role') == 'sink'
        for child in (support_entities or [])
    )


def measured_sink_aperture_failure(candidate, parent, proposed, scale):
    """Reject a measured rim that cannot cover the certified counter opening.

    Use the same 3 mm rim margin as the real assembly check. Source preparation
    supplies the rim plane and footprint; assembly still independently measures
    the actual meshes and performs its original alignment/coverage validation.
    """
    rim = (candidate.get('source_support_plane_evidence') or {}).get('bbox_m')
    footprint = candidate.get('source_visual_footprint_polygon_xy_m')
    provenance = (parent or {}).get('source_component_provenance') or {}
    hole = provenance.get('source_aperture_bounds_xy_m')
    if not rim or not footprint or not hole or not _verified_counter_component(parent):
        return None
    def rotate(point, yaw, factor):
        angle=math.radians(yaw);c,s=math.cos(angle),math.sin(angle)
        return [factor*(c*point[0]-s*point[1]),factor*(s*point[0]+c*point[1])]
    def box(points):
        return [[min(p[i] for p in points) for i in (0,1)],
                [max(p[i] for p in points) for i in (0,1)]]
    sign=-1 if (parent.get('canonical_transform') or [1])[0]<0 else 1
    opening=box([rotate([sign*x,y],parent['yaw_deg'],parent['uniform_scale'])
                 for x in (hole[0][0],hole[1][0]) for y in (hole[0][1],hole[1][1])])
    rim_box=box([rotate([x,y],proposed['yaw_deg'],scale)
                 for x in (rim[0][0],rim[1][0]) for y in (rim[0][1],rim[1][1])])
    body_box=box([rotate(point,proposed['yaw_deg'],scale) for point in footprint])
    body_center=[(body_box[0][i]+body_box[1][i])/2 for i in (0,1)]
    half_hole=[(opening[1][i]-opening[0][i])/2 for i in (0,1)]
    if any(rim_box[0][i]-body_center[i]+.003 > -half_hole[i]+1e-6
           or rim_box[1][i]-body_center[i]-.003 < half_hole[i]-1e-6 for i in (0,1)):
        return {'reason':'measured_sink_rim_cannot_cover_source_counter_aperture',
                'rim_margin_m':.003,'opening_world_size_xy_m':[2*v for v in half_hole],
                'rim_world_size_xy_m':[rim_box[1][i]-rim_box[0][i] for i in (0,1)],
                'parent_entity_id':parent['entity_id']}
    return None


def choose_candidate(entity, candidates, *, seed=0, scene_id='', committed_counts=None, local_counts=None, reuse_penalty=.75, selection_report=None, preferred_identity=None, replay_order=None, eligible_rows=None, support_entities=None, floor_plan=None, require_prepared=False):
    key = semantic_key(entity)
    policy = os.environ.get('RHG_ASSET_SELECTION_POLICY','legacy_weighted')
    surface_children = [child for child in (support_entities or []) if supported_surface_prop(child)
                        and (child.get('supported_by_entity_id') or child.get('support_entity_id')) == entity['entity_id']]
    actual_parent = next((parent for parent in (support_entities or [])
                          if parent['entity_id'] == (entity.get('supported_by_entity_id') or entity.get('support_entity_id'))), None)
    accepted, rejected = [], []
    for original_candidate in candidates:
        candidate = original_candidate
        reason = candidate_suitability(dict(entity,binding_semantic_key=key),candidate,{})
        if reason:
            pass
        elif candidate.get('annotation_replacement_blockers'):
            reason=candidate['annotation_replacement_blockers'][0]
        elif candidate.get('canonical_front_axis','+Y') not in ('+X','-X','+Y','-Y'):
            reason='placement_direction_unresolved'
        elif candidate.get('probe_rejected'):
            reason = candidate['probe_rejected']
        elif candidate.get('runtime_material_fidelity_unverified'):
            reason = 'runtime_source_material_fidelity_unverified'
        elif not semantic_match(key, candidate):
            reason = ('annotation_role_conflict' if candidate.get('annotation_role_contract',{}).get('conflict')
                      else 'annotation_role_mismatch') if annotation_role_decision(key,candidate) is False else 'semantic_mismatch'
        elif candidate.get('procedural_kind') or str(candidate.get('asset_id', '')).startswith(('procedural:', 'astra_generated:')):
            reason = 'not_real_source'
        elif not candidate.get('canonical_path'):
            reason = 'missing_source_path'
        elif candidate.get('annotation_import_contract') and not Path(candidate['canonical_path']).is_file():
            reason = 'annotation_source_file_unavailable'
        elif _counter_requires_verified_component(entity, support_entities) and not _verified_counter_component(candidate):
            reason = 'sink_counter_pair_requires_verified_component'
        elif require_prepared and not prepared_candidate(candidate):
            reason = 'current_source_geometry_material_preparation_required'
        elif (require_prepared and asset_activation_enabled() and key == 'kitchen_sink'
              and not candidate.get('source_support_plane_evidence')):
            reason = 'current_source_sink_rim_preparation_required'
        elif supported_surface_prop(entity) and candidate.get('source_support_geometry_rejection'):
            reason = 'selected_source_support_geometry_probe_failed'
        elif require_prepared and supported_surface_prop(entity) and not support_geometry_prepared(candidate):
            reason = 'current_source_support_contact_preparation_required'
        elif require_prepared and surface_children and not candidate.get('source_visual_footprint_polygon_xy_m'):
            reason = 'current_parent_visual_footprint_preparation_required'
        elif require_prepared and supported_surface_prop(entity) and actual_parent and not actual_parent.get('source_visual_footprint_polygon_xy_m'):
            reason = 'current_selected_parent_visual_footprint_preparation_required'
        elif key == 'kitchen_counter' and re.search(r'/ArtVIP/(?:Scenes|Interactive_scene)/kitchen/cupboard/', candidate['canonical_path'], re.I) and not candidate.get('source_component_provenance'):
            reason = 'integrated_sink_faucet_bundle_requires_verified_cabinet_component'
        if reason:
            classification = 'source_asset_unqualified' if candidate.get('probe_rejected') or reason in {
                'runtime_source_material_fidelity_unverified','not_real_source','missing_source_path'} else 'source_slot_incompatible'
            if candidate.get('probe_rejected') and candidate.get('probe_failure_classification'):
                classification = candidate['probe_failure_classification']
            rejected.append({'asset_id':candidate.get('asset_id'),'reason':reason,'classification':classification,
                             'global_source_rejection':False})
            continue
        source = list(candidate['dimensions_m'])
        if candidate.get('canonical_front_axis', '+Y').upper() in ('+X', '-X'):
            source[0], source[1] = source[1], source[0]
        fit_slot = list(entity['dimensions_m'])
        if key == 'mirror' and fit_slot[0] < fit_slot[1]:
            fit_slot[0], fit_slot[1] = fit_slot[1], fit_slot[0]
        if key == 'bed':
            fit_slot[2] = max(fit_slot[2], 1.35)
            if fit_slot[0] < 1.1:
                fit_slot[0] += .35
        if key == 'wardrobe':
            fit_slot[1] = min(.60, fit_slot[1] + .08)
        if key == 'cooktop':
            fit_slot[2] = .10
        if key == 'kitchen_counter' and candidate.get('source_component_provenance'):
            fit_slot[0] += .40
            fit_slot[1] += .16
        native_layout = False
        if asset_activation_enabled():
            from real_dimension_layout import applies
            native_layout = applies(entity, key)
        scale, frame_dims = (1.0, source) if native_layout else uniform_fit(source, fit_slot)
        dims = [float(v) * scale for v in candidate['dimensions_m']]
        minimum_height = 1.5 if key == 'wardrobe' else (.75 if key == 'kitchen_counter' else (.65 * entity['dimensions_m'][2] if key == 'mirror' else .45 * entity['dimensions_m'][2]))
        if key == 'coffee_table':
            minimum_height = .32
        if key in ('desk','vanity'):
            minimum_height = MINIMUM_DESK_HEIGHT_M
        if key == 'kitchen_sink':
            minimum_height = .12
        if key == 'kitchen_counter' and float(candidate.get('source_support_plane_offset_m', candidate['dimensions_m'][2])) * scale < .75:
            rejected.append({'asset_id':candidate.get('asset_id'), 'reason':'functional_worktop_height_too_low', 'dimensions_m':dims})
            continue
        if key == 'bed' and frame_dims[1] < min(1.65, .9 * entity['dimensions_m'][1]):
            rejected.append({'asset_id':candidate.get('asset_id'), 'reason':'sleeping_length_too_short', 'dimensions_m':dims})
            continue
        if scale < .1 or scale > 5 or (key not in ('plate', 'bowl', 'bottle', 'cup', 'book', 'rug', 'cooktop') and dims[2] < minimum_height) or (key == 'shower' and not .5 <= scale <= 1.5):
            rejected.append({'asset_id': candidate.get('asset_id'), 'reason': 'uniform_fit_functional_dimensions', 'uniform_scale': scale, 'dimensions_m': dims,'minimum_height_m':minimum_height,'uniform_scale_limits':[.1,5],'source_dimensions_m':list(candidate['dimensions_m']),'slot_dimensions_m':list(entity['dimensions_m'])})
            continue
        proposed = support_candidate_pose(entity,candidate,scale,dims)
        if asset_activation_enabled() and key == 'kitchen_sink' and actual_parent:
            aperture_failure = measured_sink_aperture_failure(candidate,actual_parent,proposed,scale)
            if aperture_failure:
                rejected.append({'asset_id':candidate['asset_id'],'classification':'source_slot_incompatible',
                                 'global_source_rejection':False,**aperture_failure})
                continue
        proposed['_support_qualification_pending'] = bool(surface_children and not candidate.get('source_visual_footprint_polygon_xy_m'))
        layout_plan = None
        if native_layout:
            from real_dimension_layout import placement, apply_placement
            if key == 'bed':
                proposed['yaw_deg'] = (proposed['yaw_deg'] + 360) % 360 - 180
            layout_plan, layout_failure = placement(entity,candidate,proposed,support_entities or [],floor_plan,key)
            if layout_failure:
                rejected.append({'asset_id':candidate.get('asset_id'), 'classification':'source_slot_incompatible',
                                 'global_source_rejection':False, **layout_failure})
                continue
            apply_placement(proposed, layout_plan)
        elif support_entities:
            correct_wall_fit(entity,proposed,floor_plan)
        if supported_surface_prop(entity) and actual_parent and support_geometry_prepared(proposed) and actual_parent.get('source_visual_footprint_polygon_xy_m'):
            pair = surface_fit(actual_parent,proposed)
            if not pair['passed']:
                rejected.append({'asset_id':candidate.get('asset_id'),'reason':'selected_parent_support_pair_incompatible',**pair})
                continue
            proposed['center_xy_m'] = [proposed['center_xy_m'][i]+pair['delta_xy_m'][i] for i in range(2)]
        support_failure = supported_prop_fit_failure(entity,proposed,support_entities or [])
        if support_failure:
            rejected.append({'asset_id':candidate.get('asset_id'),'reason':'required_supported_prop_outside_parent_envelope',**support_failure})
            continue
        fill = math.prod(dims) / math.prod(entity['dimensions_m'])
        score = -math.log(max(fill, 1e-12)) + .2 * abs(math.log(scale))
        # Rejected candidates need diagnostics only, not copies of annotation inventories.
        candidate = copy.deepcopy(candidate)
        if layout_plan:
            candidate['_real_dimension_layout'] = layout_plan
        if policy == 'content_diverse_v1':
            if asset_activation_enabled() and not prepared_candidate(candidate):
                # Selection over an unprepared working set must not hash gigabytes
                # of unused source payload. Exact content is verified for every
                # selected/prepared source before final binding and usage commit.
                candidate['source_content_identity'] = 'source_path:'+str(Path(candidate['canonical_path']).absolute())
                candidate['source_content_identity_basis'] = 'proposal_path_pending_content_preparation'
            else:
                candidate['source_content_identity'],candidate['source_content_identity_basis'] = source_content_identity(candidate)
            candidate['_content_diverse_selection'] = True
        accepted.append((score, str(candidate['asset_id']), candidate, scale, dims))
    if not accepted:
        if selection_report is not None:
            selection_report.update(eligible_candidate_count=0,rejected_candidates=rejected)
        raise CandidateSelectionError(entity,key,rejected)
    ordered, diagnostics = seeded_weighted_order(accepted,seed=seed,scene_id=scene_id,role=key,slot_id=entity.get('layout_slot_id',entity['entity_id']),counts=committed_counts or {},local_counts=local_counts or {},reuse_penalty=reuse_penalty,policy=policy)
    if replay_order:
        def replay_key(identity):
            # A proposal uses a source path until preparation establishes the
            # content hash. Preserve its draw across that evidence transition;
            # otherwise every newly prepared source loses to old cached sources.
            if asset_activation_enabled() and policy == 'content_diverse_v1':
                values = json.loads(identity)
                return json.dumps(values[:3],separators=(',',':'))
            return identity
        replay_rank = {}
        for index,identity in enumerate(replay_order):
            replay_rank.setdefault(replay_key(identity),index)
        ordered.sort(key=lambda row:replay_rank.get(replay_key(stable_identity(row[2])),len(replay_rank)))
        diagnostics['weighted_order'].sort(key=lambda row:replay_rank.get(replay_key(row['identity']),len(replay_rank)))
        diagnostics['replay_order_preserved'] = True
        diagnostics['replay_identity_basis'] = ('source_entry_across_preparation' if asset_activation_enabled()
                                               and policy == 'content_diverse_v1' else 'exact_legacy_identity')
    suite = next((row for row in ordered if stable_identity(row[2]) == preferred_identity),None)
    if eligible_rows is not None:
        eligible_rows.extend(ordered)
    if selection_report is not None:
        selection_report.update(diagnostics)
        selection_report['single_candidate_shortage'] = len(ordered) == 1
        selection_report['rejected_candidates'] = rejected
        selection_report['suite_break'] = bool(preferred_identity and suite is None)
    _, _, candidate, scale, dims = suite or ordered[0]
    return candidate, scale, dims, rejected


def prepared_candidate(candidate):
    if (asset_activation_enabled() and (candidate.get('binding_semantic_key') == 'kitchen_sink'
            or candidate.get('layout_slot_id') == 'kitchen_sink')
            and not candidate.get('source_support_plane_evidence')):
        return False
    frame = {'canonical_front_axis':candidate.get('canonical_front_axis') or '+Y','units':candidate.get('units'),'up_axis':candidate.get('up_axis')}
    return bool(candidate.get('source_geometry_probe_key') and candidate.get('probe_implementation_sha256') and candidate.get('source_dependency_sha256') and candidate.get('prepared_source_frame_contract') == frame and candidate.get('provisional_geometry_dimensions') is False and not candidate.get('probe_rejected') and not candidate.get('runtime_material_fidelity_unverified'))


def support_candidate_pose(entity,candidate,scale,dims):
    pose = dict(entity,dimensions_m=list(dims),uniform_scale=scale,
                yaw_deg=asset_yaw(entity.get('contract_yaw_deg',entity.get('yaw_deg',0)),candidate.get('canonical_front_axis') or '+Y'))
    pose.pop('source_support_geometry',None)
    pose.pop('source_visual_footprint_polygon_xy_m',None)
    for name in ('asset_id','source_support_geometry','source_visual_footprint_polygon_xy_m'):
        if name in candidate:
            pose[name] = candidate[name]
    return pose


def preselect_supported_props(entities,candidates,*,seed,scene_id,committed_counts=None,reuse_penalty=.75,selection_orders=None,require_prepared=False):
    """Use the same selector/replay before support checks need real prop sizes."""
    supports = copy.deepcopy(entities)
    choices,counts,report = {},{},[]
    for entity in selection_order(supports):
        if not supported_surface_prop(entity):
            continue
        selection,rows = {},[]
        prior = (selection_orders or {}).get(entity['entity_id'],{}).get('weighted_order',[])
        candidate,scale,dims,_ = choose_candidate(entity,candidates,seed=seed,scene_id=scene_id,committed_counts=committed_counts,local_counts=counts,reuse_penalty=reuse_penalty,replay_order=[row['identity'] for row in prior],selection_report=selection,eligible_rows=rows,require_prepared=require_prepared)
        choices[entity['entity_id']] = stable_identity(candidate)
        counts[candidate['asset_id']] = counts.get(candidate['asset_id'],0)+1
        if os.environ.get('RHG_ASSET_SELECTION_POLICY') == 'content_diverse_v1':
            content = 'content:'+source_content_identity(candidate)[0]
            counts[content] = counts.get(content,0)+1
        options = []
        for _,_,source,source_scale,source_dims in rows:
            option = support_candidate_pose(entity,source,source_scale,source_dims)
            correct_wall_fit(entity,option)
            option['_support_qualification_pending'] = not support_geometry_prepared(source)
            options.append(option)
        entity.update(support_candidate_pose(entity,candidate,scale,dims))
        entity['_support_fit_options'] = options
        report.append({'entity_id':entity['entity_id'],'asset_id':candidate['asset_id'],'uniform_scale':scale,'dimensions_m':dims,'selection':selection,'purpose':'real_uniformly_scaled_prop_body_for_parent_support_eligibility'})
    return choices,supports,report


def write_selection_failure(path,error,candidates,partial_selections,phase=None):
    entity = error.entity
    semantic_candidates = [candidate for candidate in candidates if semantic_match(error.semantic_key,candidate)]
    ids = {candidate['asset_id'] for candidate in semantic_candidates}
    payload = {'entity':entity,'semantic_key':error.semantic_key,'semantic_candidates':semantic_candidates,'candidate_rejections':[row for row in error.rejections if row.get('asset_id') in ids],'partial_selections':partial_selections,'binding_phase':phase,'final_binding_passed':False}
    if any(row.get('classification') == 'layout_pair_incompatible' for row in payload['candidate_rejections']):
        payload.update(classification='layout_pair_incompatible',global_source_rejection=False,
                       action='select a compatible parent/child combination from current measured candidates')
    path.write_text(json.dumps(payload,indent=2,ensure_ascii=False)+'\n')


# Only generic decorative slots whose source taxonomy is unambiguous opt in.
_FUNCTION_CATEGORY_LABELS = {
    'rug': ('rug',),
    'plant': ('plant', 'planter', 'potted_plant', 'houseplant'),
}


def bind_verified_slot_category(slot, candidate, bound):
    """Use an exact, current source taxonomy for a filename-like source label.

    Functional slots alone are not evidence of the model's identity or class.
    Keep the source label unchanged unless the independent semantic receipt,
    its referenced bytes, source/runtime bytes and canonical frame all agree.
    """
    semantic = semantic_key(slot)
    allowed = _FUNCTION_CATEGORY_LABELS.get(semantic)
    raw = candidate.get('category')
    if not allowed or slot.get('category') not in (None, semantic) or not isinstance(raw, str):
        return False
    normalized = '_'.join(raw.lower().split())
    # Canonical categories, including a conflicting known category, are never
    # relabelled. This compatibility path only repairs filename-style labels.
    if (normalized in allowed or normalized in ALIASES
            or len(normalized.split('_')) < 3
            or candidate.get('functional_slots') != [semantic]):
        return False
    evidence = bound.get('source_semantic_evidence') or candidate.get('source_semantic_evidence')
    if (not isinstance(evidence, dict)
            or evidence.get('schema') != 'rhg.source_semantic_evidence.v1'
            or evidence.get('evidence_verification') != 'current_bytes_verified'
            or evidence.get('qualification_error')):
        return False
    role = evidence.get('semantic_role') or {}
    category = role.get('contextual_category') if isinstance(role, dict) else None
    if (not isinstance(role, dict) or category not in allowed
            or role.get('catalog_roles') != [semantic]
            or role.get('asset_granularity') != 'single_object'):
        return False
    authored = evidence.get('authored_source') or {}
    if (not isinstance(authored, dict)
            or authored.get('has_multiple_objects') is True
            or (authored.get('asset_id') and authored['asset_id'] != candidate.get('asset_id'))):
        return False
    authored_category = authored.get('source_category')
    synset = authored.get('wordnet_synset')
    if (authored_category and authored_category not in allowed
            or synset and synset not in {name + '.n.01' for name in allowed}):
        return False
    for key, source_key in (('asset_id', 'asset_id'), ('asset_sha256', 'source_sha256'),
                            ('runtime_sha256', 'runtime_sha256')):
        if not candidate.get(key) or evidence.get(source_key) != candidate[key] or bound.get(key) != candidate[key]:
            return False
    transform = candidate.get('canonical_transform')
    if (not isinstance(transform, list) or len(transform) != 16
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in transform)
            or evidence.get('canonical_transform') != transform):
        return False
    refs = evidence.get('evidence_references')
    if not isinstance(refs, dict) or not isinstance(refs.get('direct_scope'), dict):
        return False
    try:
        for path_key, digest_key in (('canonical_path', 'asset_sha256'), ('runtime_path', 'runtime_sha256')):
            path = candidate.get(path_key) or candidate.get('canonical_path')
            if not path or not Path(path).is_absolute() or sha256(path) != candidate[digest_key]:
                return False
        for ref in refs.values():
            if (not isinstance(ref, dict) or not isinstance(ref.get('uri'), str)
                    or not Path(ref['uri']).is_absolute() or sha256(ref['uri']) != ref.get('sha256')):
                return False
    except (OSError, ValueError, TypeError, KeyError):
        return False
    bound['category'] = category
    bound['normalized_category'] = category
    bound['binding_category_provenance'] = {
        'schema': 'rhg.bound_category_provenance.v1',
        'method': 'current_source_semantics_and_functional_slot',
        'raw_category': raw, 'raw_normalized_category': candidate.get('normalized_category'),
        'bound_category': category, 'functional_slot': semantic,
        'asset_id': candidate['asset_id'], 'asset_sha256': candidate['asset_sha256'],
        'runtime_sha256': candidate['runtime_sha256'],
        'source_semantic_record_id': evidence.get('record_id'),
    }
    return True


def preparation_entity(slot,candidate,scale,dims):
    if candidate.get('texture_derivative_plan'):
        from texture_derivatives import ensure_runtime
        ensure_runtime(candidate)
    entity = copy.deepcopy(slot)
    for key in list(entity):
        if 'procedural' in key or key in {'real_asset_binding','asset_sha256','runtime_sha256','canonical_path','runtime_path','canonical_transform','source_support_geometry','source_visual_footprint_polygon_xy_m'}:
            entity.pop(key)
    for key,value in candidate.items():
        if key not in {'role','dimensions_m','source_record_metadata','procedural_kind'}:
            entity[key] = copy.deepcopy(value)
    source = Path(candidate['canonical_path'])
    runtime = Path(candidate.get('runtime_path') or source)
    entity.update(asset_sha256=sha256(source),runtime_sha256=sha256(runtime),runtime_path=str(runtime),source_dimensions_m=list(candidate['dimensions_m']),slot_dimensions_m=list(slot['dimensions_m']),dimensions_m=list(dims),uniform_scale=scale,canonical_front_axis=candidate.get('canonical_front_axis') or '+Y')
    transform = list(candidate.get('canonical_transform') or [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1])
    for index in (0,1,2,4,5,6,8,9,10):
        transform[index] *= scale
    entity['canonical_transform'] = transform
    entity['contract_yaw_deg'] = slot.get('contract_yaw_deg',slot.get('yaw_deg',0))
    entity['yaw_deg'] = asset_yaw(entity['contract_yaw_deg'],entity['canonical_front_axis'])
    if semantic_key(slot) == 'bed':
        entity['yaw_deg'] = (entity['yaw_deg']+360)%360-180
    entity['binding_semantic_key'] = semantic_key(slot)
    bind_verified_slot_category(slot, candidate, entity)
    return entity


def supported_prop_fit_failure(original_parent,proposed_parent,entities):
    if proposed_parent.get('_support_qualification_pending'):
        return None
    for child in entities:
        parent_id = child.get('supported_by_entity_id') or child.get('support_entity_id')
        if parent_id != original_parent['entity_id'] or not supported_surface_prop(child):
            continue
        failures = []
        for option in child.get('_support_fit_options', [child]):
            if option.get('_support_qualification_pending'):
                break
            if proposed_parent.get('real_dimension_layout'):
                from real_dimension_layout import transform_with_parent
                option = transform_with_parent(option,proposed_parent,original_parent)
            pair = surface_fit(proposed_parent,option)
            if pair['passed']:
                break
            failures.append(pair)
        else:
            return dict(failures[0], child_candidate_failures=failures)
    return None


def source_content_identity(candidate,content_cache=None):
    path = candidate.get('canonical_path') or candidate.get('runtime_path')
    dependencies = candidate.get('source_dependency_sha256') or {}
    digest = None
    for value in (dependencies.get(path),candidate.get('asset_sha256')):
        if isinstance(value,str) and re.fullmatch('[0-9a-fA-F]{64}',value):
            digest = value.lower()
            break
    if not digest and path and Path(path).is_file():
        stat = Path(path).stat()
        revision = [stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns]
        cached = (content_cache or {}).get(str(path),{})
        if not isinstance(cached,dict):
            cached = {}
        digest = cached.get('sha256') if cached.get('revision') == revision else None
        if digest and (not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest)):
            digest = None
        if not digest:
            digest = sha256(path)
        if content_cache is not None:
            content_cache[str(path)] = {'revision':revision,'sha256':digest}
    if digest:
        return 'source_sha256:'+str(digest), 'source_content_sha256'
    return 'source_path:'+str(Path(path).absolute()), 'exact_source_path_without_content_evidence'


def least_reused_distinct_assignment(nodes,reuse):
    contents=sorted({content for spec in nodes.values() for content in spec['contents']})
    slots=sorted(nodes)
    content_nodes={content:1+len(slots)+i for i,content in enumerate(contents)}
    sink=1+len(slots)+len(contents)
    graph=[[] for _ in range(sink+1)]
    def edge(source,target,cost):
        graph[source].append([target,len(graph[target]),1,cost])
        graph[target].append([source,len(graph[source])-1,0,-cost])
    priority=1+len(slots)*max((len(spec['contents']) for spec in nodes.values()),default=0)
    for index,slot in enumerate(slots,1):
        edge(0,index,0)
        for rank,content in enumerate(nodes[slot]['contents']):
            edge(index,content_nodes[content],priority*reuse[content]+rank)
    for node in content_nodes.values():
        edge(node,sink,0)
    # Unit-capacity minimum-cost flow keeps maximum diversity, then minimizes
    # global accepted reuse; residual paths can revise earlier slot decisions.
    while True:
        distance=[float('inf')]*len(graph)
        previous=[None]*len(graph)
        distance[0]=0
        for _ in range(len(graph)-1):
            changed=False
            for source,edges in enumerate(graph):
                for index,(target,reverse,capacity,cost) in enumerate(edges):
                    if capacity and distance[source]+cost < distance[target]:
                        distance[target]=distance[source]+cost
                        previous[target]=(source,index)
                        changed=True
            if not changed:break
        if previous[sink] is None:break
        target=sink
        while target:
            source,index=previous[target]
            forward=graph[source][index]
            forward[2]-=1
            graph[target][forward[1]][2]+=1
            target=source
    reverse_contents={node:content for content,node in content_nodes.items()}
    return {slot:reverse_contents[target] for index,slot in enumerate(slots,1)
            for target,reverse,capacity,cost in graph[index] if target in reverse_contents and capacity == 0}


def plan_bedroom_diversity(entities,candidates,*,seed,scene_id,committed_counts=None,reuse_penalty=.75,selection_orders=None,floor_plan=None,_candidate_limit=None,require_prepared=False):
    """Deterministic augmenting matching across bedrooms, with room suites intact."""
    groups,planned = {},{}
    content_cache,content_cache_path = {},None
    cache_root = os.environ.get('RHG_CANDIDATE_CACHE_DIR','').strip()
    if cache_root:
        content_cache_path = Path(cache_root)/'source_content_hashes.json'
        try:
            saved = json.loads(content_cache_path.read_text())
            if isinstance(saved,dict):
                content_cache = saved
        except (OSError,ValueError):
            pass
    for entity in entities:
        room = str(entity.get('room_id',entity.get('room','')))
        role = semantic_key(entity)
        bedroom = room in {'master','guest','bedroom'} or any(token in room.lower() for token in ('bedroom','bed_room','master','guest'))
        if bedroom and role in {'bed','wardrobe','desk','vanity','cabinet','bookcase'}:
            family = 'desk' if role == 'vanity' else role
            group = room+':'+entity['entity_id'] if os.environ.get('RHG_ASSET_SELECTION_POLICY') == 'content_diverse_v1' else room
            groups.setdefault(family,{}).setdefault(group,[]).append(entity)
    report = {'mechanism':'deterministic_augmenting_matching_of_hard_eligible_weighted_room_pools','identity_basis':'source_content_sha256_when_available_else_exact_source_path','groups':[]}
    for role,rooms in sorted(groups.items()):
        if len(rooms) < 2:
            continue
        nodes,slot_orders,details = {},{},{}
        limit = _candidate_limit or max(4,sum(len(slots) for slots in rooms.values())+2)
        withheld = 0
        for room,slots in sorted(rooms.items()):
            common = None
            for entity in slots:
                rows,selection = [],{}
                prior = (selection_orders or {}).get(entity['entity_id'],{}).get('weighted_order',[])
                choose_candidate(entity,candidates,seed=seed,scene_id=scene_id,committed_counts=committed_counts,reuse_penalty=reuse_penalty,replay_order=[row['identity'] for row in prior],eligible_rows=rows,selection_report=selection,support_entities=entities,floor_plan=floor_plan,require_prepared=require_prepared)
                withheld += max(0,len(rows)-limit)
                contents = {}
                for row in rows[:limit]:
                    identity,basis = source_content_identity(row[2],content_cache)
                    contents.setdefault(identity,row)
                    details.setdefault(identity,{'basis':basis,'asset_ids':set()})['asset_ids'].add(row[2]['asset_id'])
                slot_orders[entity['entity_id']] = contents
                common = set(contents) if common is None else common.intersection(contents)
            if common:
                first = slot_orders[slots[0]['entity_id']]
                nodes[room] = {'slots':slots,'contents':[identity for identity in first if identity in common]}
            else:
                # Incompatible same-room slots cannot be treated as a paired set.
                for entity in slots:
                    nodes[room+':'+entity['entity_id']] = {'slots':[entity],'contents':list(slot_orders[entity['entity_id']])}
        owners,assignments = {},{}
        def augment(node,seen):
            for content in nodes[node]['contents']:
                if content in seen:
                    continue
                seen.add(content)
                previous = owners.get(content)
                if previous is None or augment(previous,seen):
                    owners[content],assignments[node] = node,content
                    return True
            return False
        # Maximum matching is bounded by room count times eligible content edges.
        for node in sorted(nodes,key=lambda key:(len(nodes[key]['contents']),key)):
            augment(node,set())
        if os.environ.get('RHG_ASSET_SELECTION_POLICY') == 'content_diverse_v1':
            counts=committed_counts or {}
            reuse={content:int(counts.get('content:'+content,max((counts.get(aid,0) for aid in detail['asset_ids']),default=0)))
                   for content,detail in details.items()}
            assignments=least_reused_distinct_assignment(nodes,reuse)
        distinct = len(assignments)
        used_assignment=(os.environ.get('RHG_ASSET_SELECTION_POLICY') == 'content_diverse_v1'
                         and any(reuse[content] > 0 for content in assignments.values()))
        if withheld and (distinct < len(nodes) or used_assignment):
            # Expand only when the quality-weighted prefix cannot prove a full
            # assignment; ordinary rooms avoid hashing the entire source pool.
            return plan_bedroom_diversity(entities,candidates,seed=seed,scene_id=scene_id,committed_counts=committed_counts,reuse_penalty=reuse_penalty,selection_orders=selection_orders,floor_plan=floor_plan,_candidate_limit=limit*2,require_prepared=require_prepared)
        shortages = []
        for node,spec in nodes.items():
            content = assignments.get(node)
            if content is None:
                content = spec['contents'][0]
                shortages.append({'room_or_slot':node,'reason':'no_feasible_distinct_assignment_in_hard_eligible_content_pools','eligible_content_identities':spec['contents']})
            for entity in spec['slots']:
                planned[entity['entity_id']] = stable_identity(slot_orders[entity['entity_id']][content][2])
        report['groups'].append({'role':role,'bedroom_count':len(rooms),'assignment_group_count':len(nodes),'distinct_assignment_count':distinct,'eligible_content_count':len(details),'verified_pool_scope':'quality_weighted_prefix' if withheld else 'all_hard_eligible_candidates','unhashed_candidate_rows':withheld,'candidate_prefix_limit':limit,'constraint_driven_reuse':bool(shortages),'shortages':shortages,'eligible_pools':{node:spec['contents'] for node,spec in nodes.items()},'source_identities':{identity:{'basis':detail['basis'],'asset_ids':sorted(detail['asset_ids'])} for identity,detail in details.items()},'assigned_content_identities':{node:assignments.get(node,spec['contents'][0]) for node,spec in nodes.items()}})
        report['groups'][-1]['member_semantic_keys'] = sorted({semantic_key(entity) for slots in rooms.values() for entity in slots})
    if content_cache_path and content_cache:
        from stage_checkpoint import atomic_json
        content_cache_path.parent.mkdir(parents=True,exist_ok=True)
        with content_cache_path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            try:
                current = json.loads(content_cache_path.read_text())
                if isinstance(current,dict):
                    current.update(content_cache)
                    content_cache = current
            except (OSError,ValueError):
                pass
            atomic_json(content_cache_path,content_cache)
    return planned,report


def propagate_support_heights(original, bound):
    old = {e['entity_id']: e for e in original}
    new = {e['entity_id']: e for e in bound}
    visited = set()
    active = set()
    def visit(entity):
        eid = entity['entity_id']
        if eid in active:
            raise ValueError('support cycle: ' + eid)
        if eid in visited:
            return
        active.add(eid)
        parent = entity.get('supported_by_entity_id') or entity.get('support_entity_id')
        if parent in new:
            visit(new[parent])
            gap = float(old[eid]['base_z_m']) - float(old[parent]['base_z_m']) - float(old[parent]['dimensions_m'][2])
            if old[eid].get('role') == 'oven' and 'cooktop' in ' '.join(str(old[eid].get(k,'')) for k in ('entity_id','layout_slot_id','procedural_kind')):
                entity['support_surface_contact_correction_m'] = -gap
                gap = 0.0
            support_plane = float(new[parent].get('support_plane_offset_m', new[parent]['dimensions_m'][2]))
            entity['parent_support_plane_offset_m'] = support_plane
            height = float(new[parent]['base_z_m']) + support_plane + gap
            entity['support_height_correction_m'] = height - float(entity['base_z_m'])
            entity['base_z_m'] = height
        active.remove(eid)
        visited.add(eid)
    for entity in bound:
        visit(entity)


def correct_verified_tabletop_fit(bound, *, authoritative_entities=()):
    by_id = {e['entity_id']:e for e in bound}
    margin = .005
    for parent in bound:
        if parent.get('role') != 'coffee_table' or parent['dimensions_m'][0] > .40:
            continue
        children = [entity for entity in bound if supported_surface_prop(entity)
                    and (entity.get('supported_by_entity_id') or entity.get('support_entity_id')) == parent['entity_id']
                    and entity.get('role') in {'book','vase'}]
        book = next((entity for entity in children if entity['role'] == 'book'),None)
        for entity in sorted(children,key=lambda entity:entity is not book):
            if entity['entity_id'] in authoritative_entities:continue
            original = list(entity['center_xy_m'])
            angle = math.radians(parent.get('yaw_deg',0))
            cosine,sine = math.cos(angle),math.sin(angle)
            relative = [original[i]-parent['center_xy_m'][i] for i in range(2)]
            local = [cosine*relative[0]+sine*relative[1],-sine*relative[0]+cosine*relative[1]]
            half = [float(value)/2 for value in entity['dimensions_m'][:2]]
            parent_half = [float(value)/2 for value in parent['dimensions_m'][:2]]
            local = [min(max(local[i],-parent_half[i]+half[i]+margin),parent_half[i]-half[i]-margin) for i in range(2)]
            if entity is not book and book:
                offset = [book['center_xy_m'][i]-parent['center_xy_m'][i] for i in range(2)]
                local[0] = max(local[0],cosine*offset[0]+sine*offset[1]+book['dimensions_m'][0]/2+half[0]+margin)
            center = [parent['center_xy_m'][0]+cosine*local[0]-sine*local[1],parent['center_xy_m'][1]+sine*local[0]+cosine*local[1]]
            delta = [center[i]-original[i] for i in range(2)]
            if math.hypot(*delta) > .10:
                raise ValueError('supported prop correction exceeds authorized 0.10m')
            entity['center_xy_m'] = center
            entity['supported_prop_fit_correction'] = {'original_center_xy_m':original,'actual_center_xy_m':center,'delta_xy_m':delta,'support_entity_id':parent['entity_id'],'reason':'verified_small_coffee_table_contact_margin_and_sibling_visual_clearance'}


def correct_demonstrated_surface_edges(bound, *, allow_pending=False, require_measured=False, authoritative_entities=()):
    by_id = {e['entity_id']:e for e in bound}
    for entity in bound:
        if not supported_surface_prop(entity):
            continue
        parent=by_id.get(entity.get('supported_by_entity_id') or entity.get('support_entity_id'))
        if not parent:
            continue
        measured = support_geometry_prepared(entity) and bool(parent.get('source_visual_footprint_polygon_xy_m'))
        if not measured and allow_pending:
            continue
        if not measured and require_measured:
            raise ValueError('Current measured support contact/parent footprint required: '+entity['entity_id'])
        if entity['entity_id'] in authoritative_entities:
            # Joint search has already fitted the actual support region. A
            # second convex-hull inset moves valid rug-edge contacts and breaks
            # the jointly solved room. Saved full-mesh gates still run unchanged.
            continue
        pair = surface_fit(parent,entity)
        if not pair['passed']:
            description = 'body exceeds parent surface' if pair['required_correction_m'] is None else 'edge correction exceeds authorized 0.10m'
            raise ValueError('supported prop '+description+': '+entity['entity_id']+' -> '+parent['entity_id'])
        start=list(entity['center_xy_m'])
        original=list((entity.get('supported_prop_fit_correction') or {}).get('original_center_xy_m',start))
        delta=pair['delta_xy_m']
        center=[start[i]+delta[i] for i in range(2)]
        total_delta=[center[i]-original[i] for i in range(2)]
        if math.hypot(*total_delta) > .10+1e-9:
            raise ValueError('supported prop total correction exceeds authorized 0.10m: '+entity['entity_id'])
        if math.hypot(*delta) > 1e-9:
            entity['center_xy_m']=center
            entity['supported_prop_fit_correction']={'original_center_xy_m':original,'actual_center_xy_m':center,'delta_xy_m':total_delta,'support_entity_id':parent['entity_id'],'reason':'actual_supported_prop_body_outside_measured_parent_edge_5mm_margin'}


def correct_wall_fit(original, bound, floor_plan=None):
    if bound.get('real_dimension_layout'):
        return
    side = original.get('wall_anchor') or original.get('placement_side')
    bound['wall_fit_correction_xy_m'] = [0.0, 0.0]
    if side not in ('N', 'S', 'E', 'W'):
        return
    axis = 0 if side in ('E', 'W') else 1
    def extent(entity):
        angle = math.radians(float(entity['yaw_deg']))
        x, y = entity['dimensions_m'][:2]
        return (abs(math.cos(angle))*x + abs(math.sin(angle))*y, abs(math.sin(angle))*x + abs(math.cos(angle))*y)[axis]
    shift = (extent(original) - extent(bound)) / 2 * (1 if side in ('E', 'N') else -1)
    # Keep corrections local; oversized wall gaps require candidate review.
    applied = max(-.25, min(.25, shift))
    center = list(bound['center_xy_m'])
    if original.get('role') == 'mirror' and floor_plan:
        room = next((r for r in floor_plan['rooms'] if r['room_id'] == original['room_id']), None)
        if room:
            bounds = room['bounds_m']
            face = bounds[2 if side == 'E' else 3 if side == 'N' else 0 if side == 'W' else 1]
            sign = 1 if side in ('E','N') else -1
            target = face - sign * (float(floor_plan.get('wall_thickness_m', .2))/2 + extent(bound)/2)
            applied = target - center[axis]
            bound['wall_fit_functional_correction'] = 'mirror_proxy_local_wall_offset_replaced_with_room_wall_mount'
            shift = applied
    center[axis] += applied
    bound['center_xy_m'] = center
    bound['wall_fit_correction_xy_m'][axis] = applied
    bound['wall_fit_remaining_gap_m'] = abs(shift - applied)


def sha256(path):
    return _SOURCE_HASH_MEMO.digest(path)


def glb_source_metadata(path):
    with Path(path).open('rb') as stream:
        magic, version, total = struct.unpack('<III', stream.read(12))
        if magic != 0x46546c67 or version != 2:
            raise ValueError('invalid GLB header')
        length, kind = struct.unpack('<II', stream.read(8))
        if kind != 0x4e4f534a or length > 64*1024*1024 or length + 20 > total:
            raise ValueError('invalid GLB JSON chunk')
        data = json.loads(stream.read(length))
    extensions = set(data.get('extensionsRequired', [])) | set(data.get('extensionsUsed', []))
    safe = not extensions.intersection({'KHR_texture_basisu', 'KHR_draco_mesh_compression'})
    nodes = data.get('nodes', [])
    identity = [[1 if i == j else 0 for j in range(4)] for i in range(4)]
    def multiply(a,b):
        return [[sum(a[i][k]*b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
    def local(node):
        if node.get('matrix'):
            return [[node['matrix'][j*4+i] for j in range(4)] for i in range(4)]
        x,y,z,w = node.get('rotation', [0,0,0,1])
        rot = [[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)], [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)], [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]]
        scale, position = node.get('scale',[1,1,1]), node.get('translation',[0,0,0])
        return [[rot[i][j]*scale[j] for j in range(3)] + [position[i]] for i in range(3)] + [[0,0,0,1]]
    points = []
    children = {child for node in nodes for child in node.get('children', [])}
    scenes = data.get('scenes', [])
    roots = scenes[data.get('scene',0)].get('nodes',[]) if scenes else [i for i in range(len(nodes)) if i not in children]
    def visit(index,parent,active):
        if index in active:
            raise ValueError('cyclic GLB nodes')
        node = nodes[index]
        world = multiply(parent, local(node))
        if 'mesh' in node:
            for primitive in data.get('meshes',[])[node['mesh']].get('primitives',[]):
                accessor_index = primitive.get('attributes',{}).get('POSITION')
                if accessor_index is None:
                    continue
                accessor = data['accessors'][accessor_index]
                if 'min' not in accessor or 'max' not in accessor:
                    continue
                for bit in range(8):
                    point = [accessor['max' if bit & (1<<axis) else 'min'][axis] for axis in range(3)] + [1]
                    points.append([sum(world[i][j]*point[j] for j in range(4)) for i in range(3)])
        for child in node.get('children',[]):
            visit(child,world,active|{index})
    for root in roots:
        visit(root,identity,set())
    dims = [max(p[i] for p in points)-min(p[i] for p in points) for i in range(3)] if points else None
    return {'blender_safe':safe, 'extensions':sorted(extensions), 'images':data.get('images',[]), 'scene_dimensions_raw_m':dims, 'bounds_provisional':True}


def apply_geometry_probe(candidates, probe, implementation_sha256):
    from source_probe_contract import dependency_hashes_match,record_implementation_matches
    updated = []
    identity = [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]
    for candidate in candidates:
        candidate = copy.deepcopy(candidate)
        candidate.pop('probe_rejected', None)
        candidate.pop('probe_failure_classification', None)
        candidate.pop('source_geometry_probe_key', None)
        candidate.pop('probe_implementation_sha256', None)
        candidate.pop('prepared_source_frame_contract', None)
        candidate.pop('source_dependency_sha256', None)
        candidate.pop('source_material_pipeline_sha256',None)
        candidate.pop('provisional_previous_pass', None)
        candidate.pop('source_support_plane_offset_m', None)
        candidate.pop('source_support_plane_evidence', None)
        candidate.pop('source_support_geometry', None)
        candidate.pop('source_visual_footprint_polygon_xy_m', None)
        component = candidate.get('source_component_provenance') or {}
        if component.get('functional_worktop_height_m') is not None:
            candidate['source_support_plane_offset_m'] = float(component['functional_worktop_height_m'])
            candidate['source_support_plane_evidence'] = {'source':'hash_verified_component_provenance'}
        candidate['provisional_geometry_dimensions'] = True
        source = str(candidate['canonical_path'])
        runtime = str(candidate.get('runtime_path') or source)
        transform = candidate.get('canonical_transform') or identity
        for record in (list(probe.get('lookup',{}).values()) or probe.get('records', [])):
            if record.get('canonical_path') != source or record.get('runtime_path') != runtime or record.get('canonical_transform') != transform:
                continue
            if record.get('asset_sha256') != sha256(source) or record.get('runtime_sha256') != sha256(runtime):
                continue
            if not dependency_hashes_match(record,_SOURCE_HASH_MEMO):
                continue
            current = record_implementation_matches(record,implementation_sha256) and (bool(record.get('probe_implementation_scope')) or probe.get('probe_implementation_sha256') == implementation_sha256)
            if not current:
                if record.get('passed'):
                    candidate['provisional_previous_pass'] = True
                    candidate['metadata_source_dimensions_m'] = list(candidate['dimensions_m'])
                    candidate['dimensions_m'] = list(record['dimensions_m'])
                continue
            candidate['source_dependency_sha256'] = copy.deepcopy(record['source_dependency_sha256'])
            if not record.get('passed'):
                candidate['probe_rejected'] = record.get('error') or 'source_geometry_or_material_probe_failed'
                if record.get('failure_classification'):
                    candidate['probe_failure_classification'] = record['failure_classification']
            else:
                candidate.pop('probe_rejected', None)
                candidate['metadata_source_dimensions_m'] = candidate['dimensions_m']
                candidate['dimensions_m'] = record['dimensions_m']
                candidate['source_geometry_probe_key'] = record.get('key')
                if candidate.get('catalog_kind_resolution') == 'individual_Lightwheel_prop_entry_pending_source_probe':
                    candidate['catalog_kind_resolution'] = 'individual_prop_entry_current_source_geometry_verified'
                candidate['asset_sha256'] = record['asset_sha256']
                candidate['runtime_sha256'] = record['runtime_sha256']
                candidate['source_visual_footprint_polygon_xy_m'] = copy.deepcopy(record.get('measurement',{}).get('visual_footprint_polygon_xy_m'))
                candidate['probe_implementation_sha256'] = implementation_sha256
                pipeline=record.get('source_material_compatibility',{}).get('material_pipeline_sha256')
                if pipeline:candidate['source_material_pipeline_sha256']=pipeline
                if record.get('prepared_material_artifact'):
                    candidate['prepared_material_artifact']=copy.deepcopy(record['prepared_material_artifact'])
                candidate['prepared_source_frame_contract'] = copy.deepcopy(record.get('source_frame_contract'))
                candidate['provisional_geometry_dimensions'] = False
                if record.get('source_support_plane_offset_m') is not None:
                    offset = float(record['source_support_plane_offset_m'])
                    if not math.isfinite(offset) or not -1e-9 <= offset <= float(record['dimensions_m'][2])+1e-9:
                        raise ValueError('invalid measured source support plane')
                    candidate['source_support_plane_offset_m'] = max(0.0,min(offset,float(record['dimensions_m'][2])))
                    candidate['source_support_plane_evidence'] = copy.deepcopy(record.get('source_support_plane_evidence', {}))
                if record.get('source_material_fidelity_verified'):
                    candidate['runtime_material_fidelity_unverified'] = False
                from annotation_overlay import reconcile_geometry_dimensions
                candidate = reconcile_geometry_dimensions(candidate,record)
                receipt = candidate.get('annotation_dimension_consumption')
                if receipt:
                    receipt['resolution_evidence'] = {
                        'source_geometry_probe_key':record.get('key'),
                        'validated_current_implementation_sha256':implementation_sha256,
                        'record_implementation_sha256':record.get('probe_implementation_sha256'),
                        'record_implementation_scope':copy.deepcopy(record.get('probe_implementation_scope')),
                        'source_dependency_sha256':copy.deepcopy(record.get('source_dependency_sha256')),
                        'asset_sha256':record.get('asset_sha256'),'runtime_sha256':record.get('runtime_sha256'),
                        'canonical_transform':copy.deepcopy(record.get('canonical_transform')),
                        'source_frame_contract':copy.deepcopy(record.get('source_frame_contract')),
                        'annotated_dimensions_m':copy.deepcopy(receipt.get('annotated_dimensions_m')),
                        'effective_probe_dimensions_m':copy.deepcopy(record['dimensions_m']),
                    }
                    if receipt.get('conflict'):
                        candidate['annotation_dimension_conflict'] = copy.deepcopy(receipt)
            break
        updated.append(candidate)
    return updated


def apply_orientation_overrides(candidates, overrides):
    result = []
    for candidate in candidates:
        candidate = copy.deepcopy(candidate)
        for record in overrides.get('records', []):
            if record.get('canonical_path') != candidate['canonical_path']:
                continue
            if record.get('asset_sha256') != sha256(candidate['canonical_path']) or not record.get('evidence'):
                continue
            if record.get('physical_front_axis') not in ('+X','-X','+Y','-Y'):
                raise ValueError('invalid verified physical front axis')
            candidate['canonical_front_axis'] = record['physical_front_axis']
            candidate['source_headboard_axis'] = record.get('headboard_axis')
            candidate['source_orientation_evidence'] = record['evidence']
            if record.get('canonical_transform'):
                if len(record['canonical_transform']) != 16:
                    raise ValueError('invalid verified canonical transform')
                candidate['canonical_transform'] = list(record['canonical_transform'])
        result.append(candidate)
    return result


def load_explicit_source_candidates(path, library_root=None):
    candidates = json.loads(Path(path).read_text())
    if not isinstance(candidates, list):
        raise ValueError('source candidates must be a JSON list')
    for candidate in candidates:
        source = candidate['canonical_path']
        runtime = candidate.get('runtime_path') or source
        if sha256(source) != candidate.get('asset_sha256') or sha256(runtime) != candidate.get('runtime_sha256'):
            raise ValueError('explicit source candidate hash mismatch: '+candidate['asset_id'])
        component = candidate.get('source_component_provenance')
        if component:
            if component.get('wrapper_sha256') != candidate['runtime_sha256'] or not component.get('original_geometry_preserved') or not component.get('original_material_bindings_preserved'):
                raise ValueError('component source preservation or wrapper hash missing')
            kept, excluded = component.get('kept_prim_paths'), component.get('excluded_prim_paths')
            if not kept or not excluded or set(kept) & set(excluded) or not all(isinstance(p,str) and p.startswith('/') for p in kept + excluded):
                raise ValueError('component source keep/exclude paths invalid')
            files = component.get('source_files_sha256')
            if not files or any(not Path(p).is_absolute() or sha256(p) != expected for p,expected in files.items()):
                raise ValueError('component source dependency hash mismatch')
            candidate['runtime_material_fidelity_unverified'] = False
            candidate['runtime_provenance'] = 'hash_verified_original_usd_component_reference'
            continue
        provenance = candidate.get('source_derivation_provenance') or {}
        archive = Path(provenance['source_archive_path'])
        archive_md5 = hashlib.md5(archive.read_bytes()).hexdigest()
        if sha256(archive) != provenance.get('source_archive_sha256') or archive_md5 != provenance.get('source_archive_md5') or archive_md5 != (provenance.get('registered_source_file') or {}).get('md5'):
            raise ValueError('registered source archive hash mismatch: '+candidate['asset_id'])
        if not provenance.get('registered_archive_match') or not provenance.get('original_material_parameters_preserved'):
            raise ValueError('source derivation does not preserve registered original materials')
        if library_root is not None:
            index = Path(library_root) / 'registry/asset_index.sqlite3'
            conn = sqlite3.connect(index.resolve().as_uri()+'?mode=ro', uri=True)
            try:
                row = conn.execute('SELECT record_json FROM assets WHERE asset_id=?', (candidate['asset_id'],)).fetchone()
            finally:
                conn.close()
            registered = json.loads(row[0]) if row else {}
            if archive_md5 not in {item.get('md5') for item in registered.get('files',[]) if isinstance(item,dict)}:
                raise ValueError('source archive does not match authoritative registry: '+candidate['asset_id'])
        for filename, expected in provenance.get('source_files_sha256',{}).items():
            if sha256(filename) != expected:
                raise ValueError('original source file hash mismatch: '+filename)
        if not set(provenance.get('glb_embedded_image_sha256',[])).issubset(set(provenance.get('source_files_sha256',{}).values())) or not provenance.get('glb_embedded_image_sha256'):
            raise ValueError('derivative texture provenance missing')
        candidate['runtime_material_fidelity_unverified'] = False
        candidate['runtime_provenance'] = 'hash_verified_original_obj_mtl_texture_derivative'
    return candidates


def retrieval_implementation_fingerprint(source=None,*,roots=None,include_initialization=False):
    """Hash retrieval's local dependency graph, excluding downstream binding."""
    tree = ast.parse(source if source is not None else Path(__file__).read_text())
    definitions = {}
    for node in tree.body:
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
            definitions.setdefault(node.name,[]).append(node)
        elif isinstance(node,(ast.Assign,ast.AnnAssign)):
            targets = node.targets if isinstance(node,ast.Assign) else [node.target]
            for target in targets:
                for name in ast.walk(target):
                    if isinstance(name,ast.Name):
                        definitions.setdefault(name.id,[]).append(node)
        elif isinstance(node,(ast.Import,ast.ImportFrom)):
            for alias in node.names:
                definitions.setdefault(alias.asname or alias.name.split('.')[0],[]).append(node)
        elif include_initialization:
            for name in ast.walk(node):
                if isinstance(name,ast.Name) and isinstance(name.ctx,ast.Store):
                    definitions.setdefault(name.id,[]).append(node)
    # Module import/loading expressions affect retrieval even without a binding.
    initialization=[node for node in tree.body if isinstance(node,(ast.Expr,ast.Assert))] if include_initialization else []
    pending,needed = list(roots or ['_retrieve_candidates']),set()
    pending.extend(name.id for node in initialization for name in ast.walk(node) if isinstance(name,ast.Name))
    while pending:
        name = pending.pop()
        if name in needed or name not in definitions:
            continue
        needed.add(name)
        pending.extend(child.id for node in definitions[name] for child in ast.walk(node)
                       if isinstance(child,ast.Name) and child.id in definitions)
    selected = {id(node) for name in needed for node in definitions[name]} | {id(node) for node in initialization}
    nodes = [node for node in tree.body if id(node) in selected]
    # Retrieval uses source categories; annotation rules apply after retrieval.
    class SourceMatcherNames(ast.NodeTransformer):
        def visit_Name(self,node):
            if node.id == 'source_semantic_match':
                node.id = 'semantic_match'
            return node
        def visit_FunctionDef(self,node):
            if node.name == 'source_semantic_match':
                node.name = 'semantic_match'
            return self.generic_visit(node)
    nodes = [SourceMatcherNames().visit(copy.deepcopy(node)) for node in nodes]
    return hashlib.sha256(ast.dump(ast.Module(body=nodes,type_ignores=[]),include_attributes=False).encode()).hexdigest()


def generator_retrieval_fingerprint(path):
    binder=ast.parse(Path(__file__).read_text())
    retrieval=next(node for node in binder.body if isinstance(node,ast.FunctionDef) and node.name == '_retrieve_candidates')
    roots={node.attr for node in ast.walk(retrieval) if isinstance(node,ast.Attribute)
           and isinstance(node.value,ast.Name) and node.value.id == 'module'}
    return retrieval_implementation_fingerprint(Path(path).read_text(),roots=roots,include_initialization=True)


def load_candidates(library_root, helpers_dir, output_scene):
    cache_raw = os.environ.get('RHG_CANDIDATE_CACHE_DIR','').strip()
    if not cache_raw:
        return _retrieve_candidates(library_root,helpers_dir,output_scene)
    from stage_checkpoint import HashMemo, atomic_json, fingerprint
    cache = Path(cache_raw)
    cache.mkdir(parents=True,exist_ok=True)
    library_root,helpers_dir = Path(library_root),Path(helpers_dir)
    memo = HashMemo()
    generator=helpers_dir/'rhg_task_contract_generate_v16_1p_procedural_pure.py'
    layout_only = {str((helpers_dir/name).resolve()) for name in
                   ('build_native_shell_blender_v16_1g.py','run_rhg_v16_21p_procedural_pure_scene_generation.py')}
    identity = {'schema':4,'library':memo.hashes([library_root/'registry/asset_index.sqlite3',library_root/'registry/manifest.json']),
                'binder_retrieval':retrieval_implementation_fingerprint(),
                'generator_retrieval':generator_retrieval_fingerprint(generator),
                'retrieval':memo.hashes([path for path in [*helpers_dir.glob('*.py'),*(helpers_dir/'base').rglob('*.py')]
                                         if path != generator and str(path.resolve()) not in layout_only])}
    key = fingerprint(identity)
    index_sha256 = identity['library'][str((library_root/'registry/asset_index.sqlite3').resolve())]
    path = cache/('candidate_pool_'+key+'.json')
    receipt = cache/('candidate_pool_'+key+'.receipt.json')
    with (cache/'candidate_pool.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if path.is_file() and receipt.is_file():
            try:
                saved = json.loads(receipt.read_text())
                if saved.get('identity') == identity and saved.get('pool_sha256') == memo.digest(path):
                    pool = json.loads(path.read_text())
                    return pool['candidates'],{**pool['diagnostics'],'cache_hit':True,'cache_key':key,'cache_path':str(path),'pool_sha256':saved['pool_sha256'],'library_index_sha256':index_sha256}
            except (OSError,ValueError,KeyError):
                pass
        # Schema three included two layout-only entry points. All source
        # retrieval dependencies and the serialized pool still require proof.
        for legacy_receipt in sorted(cache.glob('candidate_pool_*.receipt.json')):
            try:
                saved = json.loads(legacy_receipt.read_text())
                previous = saved['identity']
                if previous.get('schema') != 3:
                    continue
                normalized = dict(previous,schema=4,retrieval={name:digest for name,digest in
                                  previous['retrieval'].items() if name not in layout_only})
                if normalized != identity:
                    continue
                legacy_pool = legacy_receipt.with_name(legacy_receipt.name.replace('.receipt.json','.json'))
                if saved['pool_sha256'] != memo.digest(legacy_pool):
                    continue
                pool = json.loads(legacy_pool.read_text())
                atomic_json(path,pool)
                pool_hash = memo.digest(path)
                atomic_json(receipt,{'identity':identity,'pool_sha256':pool_hash,
                    'compatible_legacy_receipt':str(legacy_receipt),
                    'compatible_legacy_receipt_sha256':memo.digest(legacy_receipt),
                    'excluded_layout_only_dependencies':sorted(layout_only)})
                return pool['candidates'],{**pool['diagnostics'],'cache_hit':True,'cache_key':key,
                    'cache_path':str(path),'pool_sha256':pool_hash,'library_index_sha256':index_sha256,
                    'compatible_legacy_pool_reused':True,'compatible_legacy_receipt':str(legacy_receipt)}
            except (OSError,ValueError,KeyError,TypeError):
                continue
        candidates,diagnostics = _retrieve_candidates(library_root,helpers_dir,cache)
        atomic_json(path,{'candidates':candidates,'diagnostics':diagnostics})
        pool_hash = memo.digest(path)
        atomic_json(receipt,{'identity':identity,'pool_sha256':pool_hash})
        return candidates,{**diagnostics,'cache_hit':False,'cache_key':key,'cache_path':str(path),'pool_sha256':pool_hash,'library_index_sha256':index_sha256}


def _retrieve_candidates(library_root, helpers_dir, output_scene):
    """Reuse maintained RHG retrieval and material admission in an isolated runtime."""
    env = {
        'RHG_ASSET_LIBRARY_ROOT': str(library_root),
        'RHG_ASSET_INDEX': str(library_root / 'registry/asset_index.sqlite3'),
        'RHG_OUT_ROOT': str(output_scene / '_helper_output'),
        'RHG_RUNTIME_ROOT': str(output_scene / '_helper_runtime'),
        'RHG_TEST_OUTPUT_ROOT': str(output_scene / '_helper_output'),
        'RHG_BASE_SCRIPT': str(helpers_dir / 'base/rhg_fullhome_test_generate_v2.py'),
        'RHG_PROCEDURAL_ALGORITHM_ONLY': '0', 'RHG_ASTRA_CACHE': '0',
    }
    os.environ.update(env)
    sys.path.insert(0, str(helpers_dir))
    spec = importlib.util.spec_from_file_location('fixed_binding_rhg', helpers_dir / 'rhg_task_contract_generate_v16_1p_procedural_pure.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    pools = module.load_asset_pools_v16_13(apply_admission=True)
    candidates = {}
    for pool in pools.values():
        for item in pool:
            if not item.get('procedural_kind'):
                candidates[(item.get('asset_id'), item.get('canonical_path'))] = item
    # Small bottles are absent from the generator's fixed ROLE_CFG, so retrieve
    # ACTIVE records through its maintained schema/path/dimension helpers.
    index = library_root / 'registry/asset_index.sqlite3'
    conn = sqlite3.connect(index.resolve().as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    try:
        terms = ('vase','bottle','wardrobe','television','mirror','shower','cabinet','cupboard','counter','bookcase','bookshelf','cup','mug','plate','bowl','stovetop','cooktop','hob','teatable','coffee table','tea table','bed','sofa','couch','sink','basin')
        match_sql = ' OR '.join('normalized_category LIKE ?' for _ in terms)
        rows = conn.execute("SELECT * FROM assets WHERE asset_kind IN ('OBJECT','ROOM') AND (admission_status='ACTIVE' OR (source IN ('ArtVIP','InteriorAgent','Poly Haven','Lightwheel SimReady') AND (" + match_sql + ')))', tuple('%'+t+'%' for t in terms)).fetchall()
        rug_rows = conn.execute("SELECT * FROM assets WHERE source='HSSD' AND asset_kind='OBJECT' AND normalized_category LIKE '%rug%' ORDER BY asset_id LIMIT 128").fetchall()
        rug_rows += conn.execute("SELECT * FROM assets WHERE source='HSSD' AND asset_kind='OBJECT' AND normalized_category LIKE '%vase%' ORDER BY asset_id LIMIT 32").fetchall()
    finally:
        conn.close()
    additions = []
    for row in rows:
        record = json.loads(row['record_json'])
        item = {'asset_id':row['asset_id'], 'source':row['source'], 'category':record.get('category'), 'normalized_category':row['normalized_category'], 'display_name':record.get('display_name'), 'tags':record.get('tags'), 'asset_index_admission_status':row['admission_status']}
        item['quality_tier'] = row['quality_tier'] or record.get('quality_tier')
        for quality_key in ('quality_overall','quality_score','quality','quality_grade'):
            if quality_key in record:
                item[quality_key] = copy.deepcopy(record[quality_key])
        if not any(source_semantic_match(key, item) for key in ('bottle', 'vase', 'wardrobe', 'television', 'mirror', 'shower', 'kitchen_counter', 'upper_cabinet', 'bookcase', 'plate', 'bowl', 'cup', 'cooktop', 'coffee_table', 'bed', 'sofa', 'sink', 'kitchen_sink')):
            continue
        if '/resource/' in row['asset_id'] or '/Collected_' in row['asset_id']:
            continue
        if any(token in row['asset_id'].lower() for token in ('medical_equipment', 'hospital', 'delivery_bed', '/bedding')):
            continue
        path = module.resolve_assets_table_canonical_path_v16_14(index, record)
        dims = module.assets_table_dims_v16_14(record, row)
        if not path or not dims:
            continue
        item.update(canonical_path=str(path), dimensions_m=dims, suffix=path.suffix.lower(), canonical_transform=record.get('canonical_transform') or [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1], canonical_front_axis=record.get('functional_front_axis') or record.get('front_axis') or '+Y', source_record_metadata=record)
        proxy_raw = (record.get('runtime_compatibility') or {}).get('proxy_gltf_path')
        if row['asset_id'].startswith('gso:') and proxy_raw:
            proxy_record = copy.deepcopy(record)
            proxy_record['usd_path'] = proxy_raw
            proxy = module.resolve_assets_table_canonical_path_v16_14(index, proxy_record)
            if proxy and proxy.suffix.lower() == '.glb':
                metadata = glb_source_metadata(proxy)
                if metadata['blender_safe'] and metadata['scene_dimensions_raw_m']:
                    variant = copy.deepcopy(item)
                    variant.update(runtime_path=str(proxy), suffix='.glb', dimensions_m=metadata['scene_dimensions_raw_m'], canonical_transform=(record['runtime_compatibility'].get('proxy_to_canonical') or item['canonical_transform']), runtime_provenance='registry.runtime_compatibility.proxy_gltf_path', runtime_material_fidelity_unverified=True, glb_source_metadata=metadata)
                    candidates[(item['asset_id'],str(path),str(proxy))] = variant
        if module.asset_is_blender_safe_v16_13b(item) and module.configured_material_admission_v17(item, 'vase')['admitted']:
            item['oneoff_validation_required'] = row['admission_status'] != 'ACTIVE'
            candidates[(item['asset_id'], str(path))] = item
            additions.append(item['asset_id'])
    for row in rug_rows:
        record = json.loads(row['record_json'])
        item = {'asset_id':row['asset_id'], 'source':row['source'], 'category':record.get('category'), 'normalized_category':row['normalized_category'], 'display_name':record.get('display_name')}
        item['quality_tier'] = row['quality_tier'] or record.get('quality_tier')
        for quality_key in ('quality_overall','quality_score','quality','quality_grade'):
            if quality_key in record:
                item[quality_key] = copy.deepcopy(record[quality_key])
        if not source_semantic_match('rug', item) and not source_semantic_match('vase', item):
            continue
        path = module.resolve_assets_table_canonical_path_v16_14(index, record)
        if not path or path.suffix.lower() != '.glb':
            continue
        metadata = glb_source_metadata(path)
        raw = metadata['scene_dimensions_raw_m']
        if not metadata['blender_safe'] or not raw or min(raw) <= 0:
            continue
        item.update(canonical_path=str(path), runtime_path=str(path), suffix='.glb', dimensions_m=[raw[0],raw[2],raw[1]], canonical_transform=[1,0,0,0,0,0,-1,0,0,1,0,0,0,0,0,1], canonical_front_axis='+Y', asset_index_admission_status=row['admission_status'], oneoff_validation_required=True, source_record_metadata=record, glb_source_metadata=metadata, provisional_geometry_dimensions=True)
        candidates[(item['asset_id'],str(path))] = item
        additions.append(item['asset_id'])
    return list(candidates.values()), {'pool_source': module.ASSET_POOL_SOURCE, 'pool_filter_report': module.ASSET_POOL_FILTER_REPORT, 'active_small_item_additions': additions}


def bind_scene(source_scene: Path, output_scene: Path, library_root: Path, helpers_dir: Path, *, seed=0, reuse_penalty=.75, usage_ledger=None, annotation_lookup=None,phase='final',preparation_alternatives=0,preparation_alternative_roles=()) -> dict:
    if phase not in {'propose','final'} or type(preparation_alternatives) is not int or preparation_alternatives < 0:
        raise ValueError('Invalid binding phase or preparation alternative budget')
    source_scene, output_scene, library_root, helpers_dir = map(Path, (source_scene, output_scene, library_root, helpers_dir))
    output_scene.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((source_scene / 'composition_manifest.runtime.json').read_text())
    replay_path = output_scene / 'selection_replay.json'
    replay_identity = {'seed':seed,'scene_id':manifest['scene_id'],'source_manifest_sha256':sha256(source_scene / 'composition_manifest.runtime.json'),'reuse_penalty':reuse_penalty}
    replay = json.loads(replay_path.read_text()) if replay_path.exists() else {}
    if replay.get('inputs') != replay_identity:
        replay = {'inputs':replay_identity,'initial_committed_counts':read_counts(usage_ledger)}
        replay_path.write_text(json.dumps(replay,indent=2)+'\n')
    original = copy.deepcopy(manifest['entities'])
    prepared_pool = os.environ.get('RHG_PREPARED_ASSET_POOL','').strip()
    if prepared_pool:
        if phase != 'final':
            raise ValueError('Prepared-pool mode has no online proposal/preparation phase')
        from prepared_asset_pool import load_candidates as load_prepared_candidates
        required_roles = {semantic_key(entity) for entity in original}
        candidates, diagnostics = load_prepared_candidates(prepared_pool,required_roles,seed=seed,
            scene_id=manifest['scene_id'],entities=original,helpers=helpers_dir)
        pool_identity = diagnostics['prepared_pool']['sha256']
        if replay.get('prepared_pool_sha256') != pool_identity:
            replay.pop('selection_orders',None)
        replay['prepared_pool_sha256'] = pool_identity
        (output_scene/'asset_catalog_coverage.json').write_text(json.dumps(diagnostics,indent=2)+'\n')
        (output_scene/'generated_annotation_retrieval_report.json').write_text(json.dumps({
            'mode':'sealed_prepared_pool','source_preparation_allowed':False,'pool_sha256':pool_identity},indent=2)+'\n')
    else:
        candidates, diagnostics = load_candidates(library_root, helpers_dir, output_scene)
        index_path = library_root/'registry/asset_index.sqlite3'
        retrieval_identity = {'cache_key':diagnostics.get('cache_key'),'index_sha256':diagnostics.get('library_index_sha256') or (sha256(index_path) if index_path.is_file() else None),'annotation_lookup_sha256':sha256(annotation_lookup) if annotation_lookup else None}
        annotation_index=os.environ.get('RHG_ANNOTATION_INDEX','').strip()
        if annotation_index:
            retrieval_identity['generated_annotation_index_sha256']=sha256(annotation_index)
        if replay.get('retrieval_identity') != retrieval_identity:
            replay.pop('selection_orders',None)
        replay['retrieval_identity'] = retrieval_identity
        explicit_path_raw = os.environ.get('RHG_FIXED_SOURCE_CANDIDATES','').strip()
        if explicit_path_raw:
            explicit_path = Path(explicit_path_raw)
            explicit = load_explicit_source_candidates(explicit_path, library_root)
            explicit_ids = {item['asset_id'] for item in explicit}
            candidates = [item for item in candidates if item['asset_id'] not in explicit_ids]
            candidates.extend(explicit)
            diagnostics['explicit_source_candidates_path'] = str(explicit_path)
            diagnostics['explicit_source_candidates_sha256'] = sha256(explicit_path)
        annotation_index=os.environ.get('RHG_ANNOTATION_INDEX','').strip()
        if annotation_index:
            from annotation_retrieval import merge_candidates
            candidates,generated_report=merge_candidates(candidates,annotation_index,
                Path(os.environ.get('RHG_CANDIDATE_CACHE_DIR',str(output_scene/'_candidate_cache')))/'generated_annotations',adopt_placement_contract=asset_activation_enabled())
            diagnostics['generated_annotations']=generated_report
            (output_scene/'generated_annotation_retrieval_report.json').write_text(json.dumps(generated_report,indent=2)+'\n')
        if asset_activation_enabled():
            from unified_asset_catalog import normalize_candidates, shortlist
            required_roles = {semantic_key(entity) for entity in original}
            candidates, catalog_report = normalize_candidates(candidates,library_root,
                Path(os.environ.get('RHG_CANDIDATE_CACHE_DIR',str(output_scene/'_candidate_cache')))/'unified_catalog',
                required_roles=required_roles,legacy_match=semantic_match,
                metadata_identity={'annotation_index_sha256':diagnostics.get('generated_annotations',{}).get('index_sha256'),
                                   'legacy_index_sha256':retrieval_identity['index_sha256'],
                                   'explicit_sources_sha256':diagnostics.get('explicit_source_candidates_sha256')})
            candidates, shortlist_report = shortlist(candidates,seed=seed,scene_id=manifest['scene_id'],
                roles=required_roles,limit_per_role=int(os.environ.get('RHG_ACTIVATION_ROLE_BUDGET','48')),
                attempt=preparation_alternatives)
            diagnostics['unified_catalog'] = catalog_report
            diagnostics['scene_shortlist'] = shortlist_report
            (output_scene/'asset_catalog_coverage.json').write_text(json.dumps(
                {'catalog':catalog_report,'shortlist':shortlist_report},indent=2,ensure_ascii=False)+'\n')
        if annotation_lookup:
            from annotation_overlay import apply_overlay
            candidates, consumption = apply_overlay(candidates, annotation_lookup)
            diagnostics['annotation_overlay'] = consumption
            (output_scene / 'annotation_consumption_report.json').write_text(json.dumps(consumption,indent=2,ensure_ascii=False)+'\n')
        if asset_activation_enabled():
            from unified_asset_catalog import refresh_verified_roles
            candidates = refresh_verified_roles(candidates,required_roles,source_semantic_match)
            from texture_derivatives import plan_candidates
            candidates, texture_report = plan_candidates(candidates,
                os.environ.get('RHG_TEXTURE_DERIVATIVE_ROOT',str(output_scene/'texture_derivatives')),
                os.environ.get('RHG_TEXTURE_DECODER'))
            diagnostics['texture_derivatives'] = texture_report
        orientation_path = Path(os.environ.get('RHG_FIXED_ORIENTATION_OVERRIDES', str(output_scene / 'source_orientation_overrides.json')))
        if orientation_path.is_file():
            candidates = apply_orientation_overrides(candidates, rhg_paths.resolve(json.loads(orientation_path.read_text())))
        candidates = prepare_counter_geometry_variants(candidates, original)
        probe_path = Path(os.environ.get('RHG_FIXED_GEOMETRY_PROBE', str(output_scene / 'source_geometry_probe.json')))
        from source_probe_contract import implementation_signature
        signature = implementation_signature(Path(__file__).resolve().parent, helpers_dir)
        candidates = apply_geometry_probe(candidates, json.loads(probe_path.read_text()) if probe_path.is_file() else {'records':[]}, signature)
        from support_contact_cache import apply_records, implementation_signature as support_signature
        contact_path = Path(os.environ.get('RHG_FIXED_SUPPORT_PROBE',str(output_scene/'source_support_probe.json')))
        contact_report = json.loads(contact_path.read_text()) if contact_path.is_file() else {'records':[]}
        candidates = apply_records(candidates,contact_report,blender_version=os.environ.get('RHG_PREPARATION_BLENDER_VERSION'),
                                   mdl_search_paths=[path for path in os.environ.get('RHG_MDL_SEARCH_PATH','').split(os.pathsep) if path],
                                   importer_signature=signature,support_signature=support_signature(Path(__file__).resolve().parent,signature))
        diagnostics['probe_implementation_sha256'] = signature
    (output_scene / '_candidate_snapshot.json').write_text(json.dumps(candidates,separators=(',',':'),ensure_ascii=False)+'\n')
    report = {'scene_id': manifest['scene_id'], 'source_scene': str(source_scene), 'entities': [], 'retrieval': diagnostics, 'required_real_asset_coverage': 0, 'import_failure_fallback_allowed': False}
    joint_choices = None
    if os.environ.get('RHG_JOINT_REQUEST'):
        from joint_layout import load_request, solve
        from style_attribute_consumer import load_attribute_releases
        request = load_request(os.environ['RHG_JOINT_REQUEST'])
        reader = load_attribute_releases(os.environ['RHG_ATTRIBUTE_RELEASE']) if os.environ.get('RHG_ATTRIBUTE_RELEASE') else None
        joint_choices, joint_report = solve(manifest,candidates,request,output_scene,reader,
            committed_counts=replay['initial_committed_counts'])
        report['joint_layout'] = joint_report
        prop_choices,bedroom_choices = {},{}
        prop_report=bedroom_report={'method':'included_in_joint_backtracking'}
        support_entities=copy.deepcopy(original)
    else:
        try:
            prop_choices,support_entities,prop_report = preselect_supported_props(original,candidates,seed=seed,scene_id=manifest['scene_id'],committed_counts=replay['initial_committed_counts'],reuse_penalty=reuse_penalty,selection_orders=replay.get('selection_orders',{}),require_prepared=phase=='final')
            bedroom_choices,bedroom_report = plan_bedroom_diversity(support_entities,candidates,seed=seed,scene_id=manifest['scene_id'],committed_counts=replay['initial_committed_counts'],reuse_penalty=reuse_penalty,selection_orders=replay.get('selection_orders',{}),floor_plan=manifest.get('floor_plan'),require_prepared=phase=='final')
        except CandidateSelectionError as error:
            write_selection_failure(output_scene/'binding_failure.json',error,candidates,report['entities'],phase)
            raise
    report['supported_prop_preselection'] = prop_report
    report['within_scene_bedroom_diversity'] = bedroom_report
    bound = []
    preparation_options = []
    local_counts, suites = {}, {}
    ordered_entities = selection_order(original)
    if asset_activation_enabled():
        from real_dimension_layout import binding_order
        ordered_entities = binding_order(original)
    for entity in ordered_entities:
        selection = {}
        eligible = []
        suite_key = entity.get('room_id',entity.get('room','')) if semantic_key(entity) == 'dining_chair' and os.environ.get('RHG_ASSET_SELECTION_POLICY','legacy_weighted') != 'content_diverse_v1' else None
        try:
            prior_order = replay.get('selection_orders',{}).get(entity['entity_id'],{}).get('weighted_order',[])
            if joint_choices is not None:
                candidate,pose,evidence=joint_choices[entity['entity_id']]
                candidate=copy.deepcopy(candidate)
                candidate['_real_dimension_layout']={
                    'schema':'rhg.joint_native_pose.v1','center_xy_m':pose['center_xy_m'],
                    'yaw_deg':pose['yaw_deg'],'contract_yaw_deg':pose['yaw_deg']+{'+X':0,'+Y':90,'-X':180,'-Y':-90}[candidate['canonical_front_axis']]-90,
                    'dimensions_m':candidate['dimensions_m'],'uniform_scale':1.,
                    'wall_anchor':pose['wall_anchor'],'access_box_xy_m':pose.get('_access'),
                    'companion_placements':[],'delta_xy_m':[pose['center_xy_m'][i]-entity['center_xy_m'][i] for i in range(2)],
                    'dimensions_authority':'measured_source','attribute_consumption':evidence}
                entity=copy.deepcopy(entity)
                entity['base_z_m']=pose.get('base_z_m',0)
                scale,dims,rejected=1.,list(candidate['dimensions_m']),[]
                domain_size=joint_report['domain_sizes'][entity['entity_id']]
                selection.update(method='joint_backtracking',eligible_pool_size=domain_size,
                    eligible_candidate_count=domain_size,single_candidate_shortage=domain_size==1,suite_break=False,
                    weighted_order=[{'asset_id':candidate['asset_id'],'identity':stable_identity(candidate),
                        'quality_tier':candidate.get('quality_tier'),'selection_method':'joint_backtracking',
                        'rank_scope':'selected_solution_only_not_random_weighting'}])
            else:
                candidate, scale, dims, rejected = choose_candidate(entity, candidates,seed=seed,scene_id=manifest['scene_id'],committed_counts=replay['initial_committed_counts'],local_counts=local_counts,reuse_penalty=reuse_penalty,selection_report=selection,preferred_identity=suites.get(suite_key) if suite_key is not None else prop_choices.get(entity['entity_id'],bedroom_choices.get(entity['entity_id'])),replay_order=[row['identity'] for row in prior_order],support_entities=support_entities,floor_plan=manifest.get('floor_plan'),eligible_rows=eligible,require_prepared=phase=='final')
            selection['cross_bedroom_assignment_applied'] = entity['entity_id'] in bedroom_choices
            selection['supported_prop_preselection_applied'] = entity['entity_id'] in prop_choices
            if entity['entity_id'] in bedroom_choices:
                selection['suite_break'] = False
            selection['supported_prop_compatible_reselection'] = bool(entity['entity_id'] in prop_choices and selection.get('suite_break'))
        except CandidateSelectionError as error:
            write_selection_failure(output_scene/'binding_failure.json',error,candidates,report['entities'],phase)
            raise
        if candidate.get('texture_derivative_plan'):
            from texture_derivatives import ensure_runtime
            ensure_runtime(candidate)
        selected = copy.deepcopy(entity)
        selected.pop('collision_qualification',None)
        selected.pop('source_semantic_evidence',None)
        semantic_evidence = candidate.get('source_semantic_evidence') or ((evidence or {}).get('source_semantic_evidence') if joint_choices is not None else None)
        reason = candidate_suitability(entity,candidate,request if joint_choices is not None else {},semantic_evidence)
        if reason:
            raise CandidateSelectionError(entity,semantic_key(entity),[{'asset_id':candidate.get('asset_id'),'reason':reason}])
        if semantic_evidence:
            selected['source_semantic_evidence'] = copy.deepcopy(semantic_evidence)
        if joint_choices is not None:
            from semantic_eligibility import child_sleeping_requested
            if semantic_key(entity) == 'bed' and child_sleeping_requested(entity,request):
                selected['sleeping_population'] = 'child'
        for key in list(selected):
            if 'procedural' in key or key in ('real_asset_binding', 'asset_sha256', 'runtime_path', 'runtime_sha256', 'canonical_path', 'canonical_transform', 'canonical_front_axis','source_support_geometry','source_visual_footprint_polygon_xy_m'):
                selected.pop(key)
        for key in ('asset_id', 'source', 'source_license', 'category', 'normalized_category', 'display_name', 'canonical_path', 'runtime_path', 'canonical_front_axis', 'units', 'up_axis', 'prepared_source_frame_contract', 'annotation_overlay', 'annotation_hints', 'annotation_dimension_consumption', 'annotation_dimension_conflict', 'annotation_derivative_mapping', 'annotation_role_contract', 'annotation_function_tags', 'annotation_function_evidence', 'geometry_pose', 'asset_index_admission_status', 'quality_tier', 'quality_overall', 'quality_score', 'quality', 'quality_grade', 'asset_contract', 'asset_semantic_contract_v16_17', 'oneoff_validation_required', 'source_record_metadata', 'source_geometry_probe_key', 'metadata_source_dimensions_m', 'source_headboard_axis', 'source_orientation_evidence', 'runtime_provenance', 'runtime_material_fidelity_unverified', 'provisional_geometry_dimensions', 'glb_source_metadata', 'source_derivation_provenance','source_support_geometry','source_visual_footprint_polygon_xy_m'):
            if key in candidate:
                selected[key] = copy.deepcopy(candidate[key])
        for key in ('prepared_material_artifact','runtime_material_pair_qualification','annotation_roles','annotation_role_sources','annotation_status','annotation_source',
                    'annotation_import_contract','annotation_field_values','annotation_retrieval_reference','functional_slots',
                    'catalog_roles','catalog_schema','catalog_formal_kind','catalog_formal_role','catalog_origin',
                    'catalog_effective_kind','catalog_kind_resolution','collision_qualification'):
            if key in candidate:
                selected[key]=copy.deepcopy(candidate[key])
        if candidate.get('probe_implementation_sha256'):
            selected['probe_implementation_sha256'] = candidate['probe_implementation_sha256']
        if candidate.get('provisional_previous_pass'):
            selected['provisional_previous_pass'] = True
        if candidate.get('source_dependency_sha256'):
            selected['source_dependency_sha256'] = copy.deepcopy(candidate['source_dependency_sha256'])
        if candidate.get('source_component_provenance'):
            selected['source_component_provenance'] = copy.deepcopy(candidate['source_component_provenance'])
        if candidate.get('source_geometry_variant'):
            selected['source_geometry_variant'] = copy.deepcopy(candidate['source_geometry_variant'])
        path = Path(selected['canonical_path'])
        selected['asset_sha256'] = sha256(path)
        runtime = Path(selected.get('runtime_path') or path)
        selected['runtime_path'] = str(runtime)
        selected['runtime_sha256'] = sha256(runtime)
        selected['source_content_identity'],selected['source_content_identity_basis'] = source_content_identity(selected)
        selected['suffix'] = runtime.suffix.lower()
        selected['slot_dimensions_m'] = entity['dimensions_m']
        selected['source_dimensions_m'] = candidate['dimensions_m']
        selected['dimensions_m'] = dims
        selected['uniform_scale'] = scale
        if candidate.get('source_support_plane_offset_m') is not None:
            selected['source_support_plane_offset_m'] = candidate['source_support_plane_offset_m']
            selected['support_plane_offset_m'] = candidate['source_support_plane_offset_m'] * scale
            selected['source_support_plane_evidence'] = copy.deepcopy(candidate.get('source_support_plane_evidence', {}))
        transform = list(candidate.get('canonical_transform') or [1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1])
        for index in (0,1,2,4,5,6,8,9,10):
            transform[index] *= scale
        selected['canonical_transform'] = transform
        selected['canonical_front_axis'] = candidate.get('canonical_front_axis') or '+Y'
        selected['contract_yaw_deg'] = entity.get('contract_yaw_deg', entity['yaw_deg'])
        selected['yaw_deg'] = asset_yaw(selected['contract_yaw_deg'], selected['canonical_front_axis'])
        if semantic_key(entity) == 'bed':
            selected['yaw_deg'] = (selected['yaw_deg'] + 360) % 360 - 180
            selected['headboard_orientation_adapter'] = 'existing_rhg_bed_role_plus180'
        front_angle = {'+X':0, '+Y':90, '-X':180, '-Y':-90}[selected['canonical_front_axis'].upper()]
        angle = math.radians(selected['yaw_deg'] + front_angle)
        selected['world_front_vector_xy'] = [math.cos(angle), math.sin(angle)]
        selected['binding_semantic_key'] = semantic_key(entity)
        bind_verified_slot_category(entity, candidate, selected)
        if candidate.get('native_kitchen_pair'):
            selected['native_kitchen_pair']=copy.deepcopy(candidate['native_kitchen_pair'])
        if joint_choices is not None:
            selected['pool_candidate_key']=candidate.get('pool_candidate_key')
            if candidate.get('functional_front_resolution'):
                selected['functional_front_resolution']=copy.deepcopy(candidate['functional_front_resolution'])
                selected['headboard_orientation_adapter']='joint_solver_yaw_authoritative_no_additional_rotation'
            if candidate.get('source_material_pipeline_sha256'):
                selected['source_material_pipeline_sha256']=candidate['source_material_pipeline_sha256']
            selected['style_attribute_consumption']=copy.deepcopy(evidence)
            selected['support_height_hypothesis']=copy.deepcopy(pose.get('support_height_hypothesis'))
            selected['mounting_height_policy']=copy.deepcopy(pose.get('mounting_height_policy'))
            selected['measured_wall_mount']=copy.deepcopy(pose.get('measured_wall_mount'))
            selected['floor_body_geometry_evidence']=copy.deepcopy(pose.get('floor_body_geometry_evidence'))
            selected['selected_support_surface']=copy.deepcopy(pose.get('selected_support_surface'))
            from functional_layout import apply_floor_range_pose
            apply_floor_range_pose(selected,pose)
            selected['operation_space_xy_m']=copy.deepcopy(pose.get('_access'))
            selected['room_inner_bounds_m']=copy.deepcopy(pose.get('_inner'))
            previous_support=selected.get('derived_support_relation') or {}
            if (previous_support.get('source')=='actual_floor_cover_mesh_and_furniture_bottom_contacts'
                    and previous_support.get('added_support_parent_entity_id')
                    and selected.get('support_entity_id')==previous_support['added_support_parent_entity_id']):
                authored_parent=previous_support.get('authored_support_parent_entity_id')
                if authored_parent is None:
                    selected.pop('support_entity_id',None)
                else:
                    selected['support_entity_id']=authored_parent
            for key in ('derived_support_relation','floor_cover_ancestor_height_delta_m','floor_cover_contact_evidence'):
                selected.pop(key,None)
                if key in pose:selected[key]=copy.deepcopy(pose[key])
            if pose.get('derived_support_relation'):
                selected['support_entity_id']=pose['support_entity_id']
        selected['functional_fit_corrections'] = []
        if semantic_key(entity) == 'mirror':
            selected['functional_fit_corrections'].append('baseline_mirror_xy_dimensions_swapped_to_width_depth')
        if semantic_key(entity) == 'bed':
            selected['functional_fit_corrections'].append('headboard_height_envelope_1.35m')
            if entity['dimensions_m'][0] < 1.1:
                selected['functional_fit_corrections'].append('single_bed_width_envelope_increased_0.35m_to_preserve_sleeping_length')
        if semantic_key(entity) == 'wardrobe':
            selected['functional_fit_corrections'].append('depth_envelope_increased_by_up_to_0.08m_for_full_height')
        if semantic_key(entity) == 'kitchen_counter' and candidate.get('source_component_provenance'):
            selected['functional_fit_corrections'].append({'reason':'authorized_plain_counter_worktop_height_envelope', 'original_slot_dimensions_m':list(entity['dimensions_m']), 'adjusted_fit_dimensions_m':[entity['dimensions_m'][0]+.40,entity['dimensions_m'][1]+.16,entity['dimensions_m'][2]]})
        if candidate.get('_real_dimension_layout'):
            from real_dimension_layout import apply_placement, move_supported_children, move_bedside_companions
            apply_placement(selected, candidate['_real_dimension_layout'])
            if joint_choices is None:
                move_supported_children(selected, entity, [original, support_entities])
                move_bedside_companions(selected, [original, support_entities])
            selected['functional_fit_corrections'] = ['native_dimensions_with_room_and_opening_placement']
        else:
            correct_wall_fit(entity, selected, manifest.get('floor_plan'))
        bound.append(selected)
        for index,support_entity in enumerate(support_entities):
            if support_entity['entity_id'] == selected['entity_id']:
                support_entities[index] = dict(selected, _support_fit_options=support_entity.get('_support_fit_options',[]))
                break
        if phase == 'propose':
            matched = [item for item in candidates if semantic_match(semantic_key(entity),item)]
            priority = 0 if any(item.get('probe_rejected') for item in matched) else 1 if any(item.get('metadata_source_dimensions_m') and item['metadata_source_dimensions_m'] != item['dimensions_m'] for item in matched) else 2
            preparation_options.append((priority,entity,eligible,selected))
        if suite_key is None or suites.get(suite_key) != stable_identity(candidate):
            local_counts[selected['asset_id']] = local_counts.get(selected['asset_id'],0)+1
            if os.environ.get('RHG_ASSET_SELECTION_POLICY') == 'content_diverse_v1':
                content = 'content:'+selected['source_content_identity']
                local_counts[content] = local_counts.get(content,0)+1
        if suite_key is not None:
            suites[suite_key] = stable_identity(candidate)
        report['entities'].append({'entity_id': entity['entity_id'], 'semantic_key': selected['binding_semantic_key'], 'asset_id': selected['asset_id'], 'canonical_path': str(path), 'source_dimensions_m': candidate['dimensions_m'], 'slot_dimensions_m': entity['dimensions_m'], 'dimensions_m': dims, 'uniform_scale': scale, 'rejected_candidates': rejected})
        report['entities'][-1]['selection'] = selection
        report['entities'][-1]['source_content_identity'] = selected['source_content_identity']
        report['entities'][-1]['source_content_identity_basis'] = selected['source_content_identity_basis']
    if joint_choices is None:
        propagate_support_heights(original, bound)
    authoritative_entities={eid for eid,(_,pose,_) in (joint_choices or {}).items()
        if (pose.get('selected_support_surface') or {}).get('status')=='measured'}
    if phase == 'final':
        correct_verified_tabletop_fit(bound,authoritative_entities=authoritative_entities)
    correct_demonstrated_surface_edges(bound,allow_pending=phase=='propose',require_measured=phase=='final',
                                      authoritative_entities=authoritative_entities)
    if joint_choices is not None:
        (output_scene/'joint_support_pose_authority.json').write_text(json.dumps({
            'authoritative_entities':sorted(authoritative_entities),
            'authority':'joint_measured_support_region_before_metric_freeze',
            'legacy_inset_repairs_skipped_for_measured_poses':True,
            'independent_saved_mesh_support_and_collision_gates':'unchanged_required'},indent=2))
    for row, entity in zip(report['entities'], bound):
        for key in ('asset_sha256','runtime_sha256','runtime_path','runtime_provenance','runtime_material_fidelity_unverified','provisional_geometry_dimensions','canonical_transform','canonical_front_axis','center_xy_m','base_z_m','wall_fit_correction_xy_m','wall_fit_remaining_gap_m','support_height_correction_m','support_surface_contact_correction_m','supported_prop_fit_correction','functional_fit_corrections','source_geometry_probe_key','source_orientation_evidence','source_headboard_axis','oneoff_validation_required','real_dimension_layout','real_dimension_parent_translation','collision_qualification'):
            if key in entity:
                row[key] = copy.deepcopy(entity[key])
    if joint_choices is not None:
        from joint_layout import relation_errors
        drift=[]
        for item in bound:
            _,pose,_=joint_choices[item['entity_id']]
            if math.dist(item['center_xy_m'],pose['center_xy_m'])>.002 or abs(item.get('base_z_m',0)-pose.get('base_z_m',0))>.005:
                drift.append({'entity_id':item['entity_id'],'reason':'post_binding_pose_changed'})
        drift.extend(relation_errors({e['entity_id']:e for e in bound},joint_report['relations']))
        if drift:
            (output_scene/'joint_post_binding_failure.json').write_text(json.dumps(drift,indent=2)+'\n')
            raise ValueError('Joint solution changed during support correction; see joint_post_binding_failure.json')
        manifest['joint_request']={'sha256':request['_sha256'],'task_text':request['task_text'],'mode':request['mode'],'relations':joint_report['relations']}
        manifest['joint_layout_constraint_evidence']=joint_report.get('structural_constraint_evidence')
        manifest['joint_request']['effective_policies']=joint_report['effective_policies']
    manifest['entities'] = bound
    if joint_choices is None and phase == 'final' and os.environ.get('RHG_ASSET_SELECTION_POLICY') == 'content_diverse_v1':
        sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
        from bed_head_window_contract import synchronize_final_bed_windows
        synchronize_final_bed_windows(manifest)
        report['bed_head_window_contract']=copy.deepcopy(manifest['bed_head_window_contract'])
    if annotation_lookup:
        from annotation_overlay import dimension_consumption_report
        dimension_report = dimension_consumption_report(bound,diagnostics.get('annotation_overlay',{}))
        report['annotation_dimension_consumption'] = dimension_report
        manifest['annotation_dimension_consumption'] = dimension_report
        (output_scene/'annotation_dimension_consumption_report.json').write_text(json.dumps(dimension_report,indent=2,ensure_ascii=False)+'\n')
    manifest['fixed_layout_real_asset_binding'] = {'source_scene': str(source_scene), 'uniform_scale_only': True, 'preserve_source_materials': True,'binding_phase':phase,'final_binding_passed':phase=='final',
                                                 'selection_policy':os.environ.get('RHG_ASSET_SELECTION_POLICY','legacy_weighted')}
    report.update(binding_phase=phase,final_binding_passed=phase=='final',usage_commit_allowed=False,real_source_proposal_coverage=1.0)
    report['required_real_asset_coverage'] = 1.0 if phase == 'final' else 0.0
    if phase == 'propose':
        from probe_selected_assets import source_key,unscaled_transform
        requested,keys = [],set()
        def add_request(item,purpose):
            key = source_key(item,unscaled_transform(item['canonical_transform'],item['uniform_scale']))
            if key in keys:
                return False
            keys.add(key)
            item = copy.deepcopy(item)
            item['preparation_request_purpose'] = purpose
            requested.append(item)
            return True
        selected_prepared_count = 0
        for _,_,_,item in preparation_options:
            if prepared_candidate(item):
                selected_prepared_count += 1
            else:
                add_request(item,'required_selected_source')
        required_count = len(requested)
        extra_count = 0
        per_role_budget = int(os.environ.get('RHG_ACTIVATION_PREPARATION_PER_ROLE','2')) if asset_activation_enabled() else 0
        role_counts = {}
        total_budget = (per_role_budget+preparation_alternatives)*len({semantic_key(option[1]) for option in preparation_options}) if per_role_budget else preparation_alternatives
        options = sorted(preparation_options,key=lambda option:option[0])
        for rank in range(max((len(option[2]) for option in options),default=0)):
            for _,slot,rows,_ in options:
                role = semantic_key(slot)
                if not per_role_budget and preparation_alternative_roles and role not in preparation_alternative_roles:
                    continue
                if per_role_budget and role_counts.get(role,0) >= per_role_budget+preparation_alternatives:
                    continue
                if extra_count >= total_budget:
                    break
                if rank >= len(rows):
                    continue
                _,_,candidate,scale,dims = rows[rank]
                if prepared_candidate(candidate) and not (asset_activation_enabled() and role == 'kitchen_sink'
                        and not candidate.get('source_support_plane_evidence')):
                    continue
                item = preparation_entity(slot,candidate,scale,dims)
                if add_request(item,'bounded_quality_weighted_alternative'):
                    item['entity_id'] = slot['entity_id']+'__preparation_alternative_'+str(extra_count)
                    requested[-1]['entity_id'] = item['entity_id']
                    extra_count += 1
                    role_counts[role] = role_counts.get(role,0)+1
            if extra_count >= total_budget:
                break
        preparation = {'schema':'rhg.source_preparation_request.v1','scene_id':manifest['scene_id'],'binding_phase':'propose','preparation_only':True,'final_binding_passed':False,'entities':requested,'required_source_count':required_count,'selected_prepared_count':selected_prepared_count,'alternative_count':extra_count,'alternative_budget':total_budget,'alternative_roles':list(preparation_alternative_roles),'alternative_role_counts':role_counts}
        (output_scene/'source_preparation_manifest.json').write_text(json.dumps(preparation,indent=2,ensure_ascii=False)+'\n')
        report['source_preparation'] = {key:value for key,value in preparation.items() if key != 'entities'}
        report['source_preparation']['manifest_path'] = str(output_scene/'source_preparation_manifest.json')
        support_parents = {entity.get('supported_by_entity_id') or entity.get('support_entity_id') for entity in bound if supported_surface_prop(entity)}
        contact_requests = [copy.deepcopy(entity) for entity in bound if
                            (supported_surface_prop(entity) and not support_geometry_prepared(entity))
                            or (entity['entity_id'] in support_parents and not entity.get('source_visual_footprint_polygon_xy_m'))]
        if per_role_budget:
            existing_ids = {entity['entity_id'] for entity in contact_requests}
            contact_requests.extend(copy.deepcopy(entity) for entity in requested if
                entity['entity_id'] not in existing_ids and supported_surface_prop(entity) and not support_geometry_prepared(entity))
        contact_preparation = {'schema':'rhg.source_support_preparation.v1','scene_id':manifest['scene_id'],
                               'preparation_only':True,'entities':contact_requests}
        (output_scene/'source_support_preparation_manifest.json').write_text(json.dumps(contact_preparation,indent=2,ensure_ascii=False)+'\n')
        report['support_contact_preparation'] = {'required_entity_count':len(contact_requests),'probe_cache':str(contact_path)}
    report['bound_entity_count'] = len(bound)
    report['selection_policy'] = {'seed':seed,'reuse_penalty':reuse_penalty,'initial_committed_counts':replay['initial_committed_counts'],'local_use_counts':local_counts,'usage_commit':'runner_after_structural_acceptance'}
    role_summary = {}
    for row in report['entities']:
        summary = role_summary.setdefault(row['semantic_key'],{'eligible_pool_sizes':[],'selected_use_counts':{},'quality_tiers':{},'single_candidate_slots':0,'suite_breaks':0})
        summary['eligible_pool_sizes'].append(row['selection']['eligible_pool_size'])
        summary['selected_use_counts'][row['asset_id']] = summary['selected_use_counts'].get(row['asset_id'],0)+1
        selected_order = next(item for item in row['selection']['weighted_order'] if item['asset_id'] == row['asset_id'])
        tier = selected_order.get('quality_tier') or 'unspecified'
        summary['quality_tiers'][tier] = summary['quality_tiers'].get(tier,0)+1
        summary['single_candidate_slots'] += int(row['selection']['single_candidate_shortage'])
        summary['suite_breaks'] += int(row['selection']['suite_break'])
    for summary in role_summary.values():
        summary['unique_assets'] = len(summary['selected_use_counts'])
        summary['maximum_use_share'] = max(summary['selected_use_counts'].values())/sum(summary['selected_use_counts'].values())
    report['role_selection_summary'] = role_summary
    replay['selection_orders'] = {row['entity_id']:row['selection'] for row in report['entities']}
    replay_path.write_text(json.dumps(replay,indent=2)+'\n')
    for name, value in [('composition_manifest.runtime.json', manifest), ('asset_binding_report.json', report)]:
        (output_scene / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')
    scene_manifest = json.loads((source_scene / 'SceneManifest.v16.json').read_text())
    scene_manifest['entities'] = copy.deepcopy(bound)
    if 'bed_head_window_contract' in manifest:
        scene_manifest['windows']=copy.deepcopy(manifest.get('metric_layout_contract',{}).get('windows',[]))
        scene_manifest['bed_head_window_contract']=copy.deepcopy(manifest['bed_head_window_contract'])
    scene_manifest['fixed_layout_real_asset_binding'] = manifest['fixed_layout_real_asset_binding']
    (output_scene / 'SceneManifest.v16.json').write_text(json.dumps(scene_manifest, indent=2, ensure_ascii=False) + '\n')
    return report


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    for name in ('source-scene', 'output-scene', 'library-root', 'helpers-dir'):
        parser.add_argument('--' + name, required=True, type=Path)
    parser.add_argument('--geometry-probe', type=Path)
    parser.add_argument('--support-probe', type=Path)
    parser.add_argument('--orientation-overrides', type=Path)
    parser.add_argument('--source-candidates', type=Path)
    parser.add_argument('--seed', type=int, default=0)
    parser.add_argument('--reuse-penalty', type=float, default=.75)
    parser.add_argument('--usage-ledger', type=Path)
    parser.add_argument('--annotation-lookup', type=Path)
    parser.add_argument('--phase',choices=('propose','final'),default='final')
    parser.add_argument('--preparation-alternatives',type=int,default=0)
    parser.add_argument('--preparation-alternative-role',action='append',default=[])
    parser.add_argument('--blender-version',default=os.environ.get('RHG_PREPARATION_BLENDER_VERSION'))
    args = parser.parse_args()
    if args.geometry_probe and not args.blender_version:
        parser.error('--blender-version or declared RHG_PREPARATION_BLENDER_VERSION is required with geometry probes')
    from source_probe_contract import configure_preparation_context
    configure_preparation_context([path for path in os.environ.get('RHG_MDL_SEARCH_PATH','').split(os.pathsep) if path],args.blender_version)
    if args.blender_version:
        os.environ['RHG_PREPARATION_BLENDER_VERSION'] = args.blender_version
    if args.support_probe:
        os.environ['RHG_FIXED_SUPPORT_PROBE'] = str(args.support_probe)
    if args.geometry_probe:
        os.environ['RHG_FIXED_GEOMETRY_PROBE'] = str(args.geometry_probe)
    if args.orientation_overrides:
        os.environ['RHG_FIXED_ORIENTATION_OVERRIDES'] = str(args.orientation_overrides)
    if args.source_candidates:
        os.environ['RHG_FIXED_SOURCE_CANDIDATES'] = str(args.source_candidates)
    result = bind_scene(args.source_scene, args.output_scene, args.library_root, args.helpers_dir,seed=args.seed,reuse_penalty=args.reuse_penalty,usage_ledger=args.usage_ledger,annotation_lookup=args.annotation_lookup,phase=args.phase,preparation_alternatives=args.preparation_alternatives,preparation_alternative_roles=args.preparation_alternative_role)
    print(json.dumps({k: result[k] for k in ('scene_id', 'bound_entity_count', 'required_real_asset_coverage')}, ensure_ascii=False))
