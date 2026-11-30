"""Function checks before native asset binding; no geometry qualification."""


def storage_semantic_reason(candidate, evidence):
    """Require identity-bound generic cabinet semantics for utility storage.

    Native cabinet matching also includes media consoles. That broad alias is
    insufficient for bathroom utility storage. Unknown source evidence remains
    unknown; it must not be repaired by relabeling a selected TV cabinet.
    """
    if (evidence.get('qualification_error')
            or evidence.get('asset_id') != candidate.get('asset_id')
            or evidence.get('source_sha256') != candidate.get('asset_sha256')
            or evidence.get('runtime_sha256') != candidate.get('runtime_sha256')
            or evidence.get('canonical_transform') != candidate.get('canonical_transform')
            or any(evidence.get(k) is None for k in
                   ('asset_id','source_sha256','runtime_sha256','canonical_transform'))):
        return 'utility_storage_source_identity_unqualified'
    source = evidence.get('authored_source') or {}
    category = (evidence.get('semantic_role') or {}).get('contextual_category')
    synset = source.get('wordnet_synset')
    if category in {'media_console','tv_stand'} or synset == 'tv_stand.n.01':
        return 'utility_storage_source_is_media_console'
    generic = {'cabinet','storage_cabinet','cupboard'}
    if category in generic and (synset in {'cabinet.n.01','cupboard.n.01','storage_cabinet.n.01'}
                                or source.get('source_category') in generic):
        return None
    if category is None or category in generic:
        return 'utility_storage_source_function_unknown'
    return 'utility_storage_source_function_unqualified'
