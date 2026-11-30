from engine.floor_cover_contacts import is_floor_cover


def test_category_routes_soft_floor_covers_only():
    for category in ('rug', 'carpet', 'floor_mat', 'doormat'):
        assert is_floor_cover({'category': category, 'role': 'decoration'})


def test_ordinary_furniture_and_walls_do_not_route_to_cover_proof():
    for category in ('wall', 'cabinet', 'sofa', 'bed', 'dining_table'):
        assert not is_floor_cover({'category': category})
        assert not is_floor_cover({'category': category, 'role': 'rug'})


def test_legacy_role_and_unknown_category():
    assert is_floor_cover({'role': 'rug'})
    assert not is_floor_cover({})
