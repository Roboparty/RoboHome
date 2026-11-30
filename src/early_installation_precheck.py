"""Early installation evidence check after verified source staging.
This never admits geometry or infers missing mounting information.
"""
import copy
def check_before_preparation(candidate, release, entity):
    from installation_contracts import INSTALLATIONS, _category, _source_installation
    if not isinstance(entity, dict) or _category(entity) not in INSTALLATIONS:
        return None
    staged=copy.deepcopy(candidate)
    staged['source_attribute_release']=copy.deepcopy(release)
    installation,basis,reason=_source_installation(staged)
    return dict(schema='rhg.early_installation_check.v1',entity_id=entity.get('entity_id'),
        asset_id=candidate['asset_id'],reason=reason,source_installation=installation,
        metadata_basis=basis,scope='source_installation_evidence_only; final_native_geometry_required')
