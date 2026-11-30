"""Conservative capability rejection after source staging, before model preparation.

This is entity-local negative evidence, not asset qualification. In particular,
optional surface children never make a parent permanently invalid. The legacy
post-preparation guard remains authoritative for those cases.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path

# In the release-driven preparation branch these reviewed implementations keep
# the staged catalog roles. Changed code falls back to normal preparation.
PRODUCER_HASHES = {
 'scripts/capture_pool_surfaces.py': {'0212cc725b8309d8abd4085d1f05bcc5d9accede67e246cc407e86b2aafa590e'},
 'scripts/prepare_cabinet_layout_evidence.py': {'6ecefcc30c9d4b05ec7a736fcc48cc67ce998cb7a3e778f71080ee49231c33d9',
  '19d8ff93f3ad15d565e753cca183d1ddcda33eee4ef768cec492564cace53c55'},
 'scripts/prepare_asset_pool.py': {'9cb17e3a1f7af10a3f94a2c0f840a09b41c7577037421d12c9d06e77656ac826',
  '26ee734caf4cfa9ceffac93ca93e4521dac8fb488c5cf712c4eabdf6d7e4a770'},
 'scripts/internal/scene_generation/real_assets/source_release_preparation.py': {'c838ac241b0683244415bc0b514e10254538e443a631069cca4aa3601b6bd704', 'e1b9b78b42402abed3fd3bfb39d3660eb8f3649889dc1a3814268bd2337d56f2'},
 # The reviewed bound-category repair touches only rug/plant labels and
 # preserves cabinet catalog roles and their surface-production behaviour.
 'scripts/internal/scene_generation/real_assets/bind_fixed_layout.py': {
  'f3d2859b93df2e2bb61fef3b3c1b7b5df6c58ddd0388ce881108aabba631f281',
  '1d4e75c797a56766ba0145f079160c5ae69a982a791d5960446a794c9afc007e',
  'a0d608f6482c3f3f981297bad5b88c5b818bbf62d661ba15f263654a16782308'},
 'scripts/internal/scene_generation/real_assets/support_contact_cache.py': {'02b6915dc171ce48edf23c1771765e2d5824adfa0e5636933bd6793d390a7c54'},
 'scripts/internal/scene_generation/real_assets/source_support.py': {'367ba6c2a5b4b424f12294e8b700e4be97f1165aeaab7c7e3e288669cf76d26c'},
}
EXCEPTION_FIELDS = ('source_component_provenance', 'source_support_plane_evidence',
 '_surface_feedback', 'native_kitchen_pair', 'pool_counter_reflection',
 'runtime_release_selection', 'texture_derivative_plan')
IDENTITY_FIELDS = ('asset_id','asset_sha256','runtime_sha256','canonical_transform')


def _sha(path):
 from native_asset_activation import _sha as checked_sha
 return checked_sha(path)


def _producer_state(source):
 values={}
 for name,expected in PRODUCER_HASHES.items():
  path=Path(source)/name
  if not path.is_file(): return None
  values[str(path.resolve())]=_sha(path)
  if values[str(path.resolve())] not in expected: return None
 return values


def _surface_records(runtime,request,pins):
 """Use the original surface loader and validate every referenced evidence file."""
 from layout_surface_feedback import load
 path=runtime.get('prepared_support_surfaces')
 if not path: return None
 path=Path(path);pins[str(path.resolve())]=_sha(path)
 index=json.loads(path.read_text())
 if index.get('schema')!='rhg.prepared_support_surfaces.v1':
  raise ValueError('unsupported_surface_index')
 refs=list(request.get('support_surface_feedback',[]))
 for ref in index.get('sources',[]):
  if ref not in refs:refs.append(ref)
 for ref in refs:
  digest=_sha(ref['path']);pins[str(Path(ref['path']).resolve())]=digest
  if digest!=ref['sha256']:raise ValueError('index_source_hash_changed: '+ref['path'])
 return load({'support_surface_feedback':refs})


def check_before_preparation(runtime,candidate,entity,native):
 """Called only after release, source/dependency and existing-pool checks.

 None: irrelevant or disabled. A deferred audit is a hint only. Rejected audits
 require a protected surface child, pinned producer code and no existing evidence.
 Unknown role combinations and potentially geometry-derived components defer.
 """
 if not runtime.get('layout_surface_role_precheck',True):return None
 request=runtime.get('activation_attribute_request')
 if not isinstance(request,dict) or not isinstance(entity,dict):return None
 eid=entity.get('entity_id')
 entities=request.get('entities')
 if not eid or not isinstance(entities,list) or not any(e.get('entity_id')==eid for e in entities):return None
 from source_support import support_mode
 children=[e for e in entities if (e.get('supported_by_entity_id') or e.get('support_entity_id'))==eid
           and support_mode(e)=='surface']
 if not children:return None
 roles=candidate.get('catalog_roles')
 audit=dict(schema='rhg.early_surface_capability.v1',entity_id=eid,asset_id=candidate.get('asset_id'),
  catalog_roles=roles,status='deferred',reason=None,geometry_qualified=False,
  scope='this_entity_and_protected_surface_dependencies_only',
  surface_children=[e['entity_id'] for e in children])
 def defer(reason):audit['reason']=reason;return audit
 # Intentionally narrow: unrecognised/extended roles are not rejected.
 if (not isinstance(roles,list) or not roles or
     not all(isinstance(role,str) and role for role in roles) or set(roles)!={'cabinet'}):
  return defer('role_combination_outside_reviewed_early_policy')
 if any(candidate.get(k) or entity.get(k) for k in EXCEPTION_FIELDS):
  return defer('component_or_existing_source_evidence_requires_native_path')
 from furnishing_fulfillment import protected_entities
 protected=protected_entities(request)
 hard=[e['entity_id'] for e in children if e['entity_id'] in protected]
 audit['protected_surface_children']=hard
 if not hard:return defer('surface_children_are_optional_keep_parent_candidate')
 pins=_producer_state(native.root)
 if pins is None:return defer('producer_version_unreviewed')
 if runtime.get('artifact_cache_root'):
  from prepared_artifact_cache import lookup_prepared_candidate
  if lookup_prepared_candidate(runtime,candidate,native) is not None:
   return defer('verified_prepared_artifact_preserved')
 records=_surface_records(runtime,request,pins)
 if records is None:return defer('surface_index_unavailable')
 identity={k:candidate.get(k) for k in IDENTITY_FIELDS}
 key=candidate.get('pool_candidate_key')
 if key in records:
  if records[key]['identity']!=identity:raise ValueError('cache_identity_changed: '+str(key))
  return defer('existing_identity_checked_surface_preserved')
 # A different prepared key for the same source may still become usable.
 if any(row.get('identity',{}).get('asset_id')==candidate.get('asset_id') for row in records.values()):
  return defer('same_asset_surface_variant_requires_native_path')
 for path,digest in pins.items():
  if _sha(path)!=digest:raise ValueError('input_changed_during_early_surface_precheck: '+path)
 audit.update(status='rejected',reason='current_surface_producer_skips_all_catalog_roles',
  input_sha256=pins,preparation_skipped=True,final_layout_qualified=False)
 return audit
