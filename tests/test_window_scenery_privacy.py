from types import SimpleNamespace

from engine.source.scripts.internal.scene_generation.real_assets.presentation_windows import show_for_view


def test_persistent_scenery_keeps_frosted_glass_visible_in_every_view():
    glass = SimpleNamespace(hide_render=True)
    backdrop = SimpleNamespace(hide_render=True)
    bpy = SimpleNamespace(data=SimpleNamespace(objects={'glass': glass, 'backdrop': backdrop}))
    receipt = {'persistent': True, 'records': [{
        'glass_object': 'glass', 'object': 'backdrop', 'window_id': 'bath',
        'room_id': 'bathroom', 'preserve_frosted_glass': True,
    }]}
    assert show_for_view(bpy, receipt, {'room_id': 'bathroom'}) == ['bath']
    assert not glass.hide_render, 'outdoor image must not remove bathroom privacy glass'
    assert not backdrop.hide_render
