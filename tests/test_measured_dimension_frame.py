from dynamic_retrieval import _canonical_metadata


def test_measured_import_frame_is_already_canonical_metres():
    dims = [0.6, 0.5, 0.9]
    actual, reason = _canonical_metadata(dims, {'dimensions_frame': 'measured_import_canonical_XYZ_m'})
    assert actual == dims
    assert reason == 'declared_canonical_Z_up_no_transform'


def test_measured_label_does_not_override_preview_scope():
    actual, reason = _canonical_metadata([1., 2., 3.], {
        'dimensions_frame': 'measured_import_canonical_XYZ_m',
        'canonical_transform_scope': 'offline_preview'})
    assert actual is None


def test_unverified_legacy_frame_stays_rejected():
    actual, reason = _canonical_metadata([1., 2., 3.], {
        'dimensions_frame': 'legacy_registry_XYZ_frame_unverified'})
    assert actual is None
