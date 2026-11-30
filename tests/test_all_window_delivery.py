from types import SimpleNamespace as NS
import pytest
from engine.source.scripts.internal.scene_generation.real_assets import presentation_windows as windows


class Frame(dict):
    def __init__(self, name, entity_id=None):
        super().__init__(entity_id=entity_id)
        self.name, self.type = name, 'MESH'


def test_groups_every_window_and_all_parts_without_touching_doors_or_furniture():
    plan = {'windows': [{'window_id': 'master'}, {'window_id': 'dining'}]}
    objects = [Frame('frame__master__left'), Frame('frame__master__mullion1'),
               Frame('frame__dining__top'), Frame('door_frame__dining__top'),
               Frame('frame__master__furniture', 'wardrobe'), Frame('frame__master_extra__left')]
    groups = windows.window_frame_groups(objects, plan)
    assert {k: [o.name for o in v] for k, v in groups.items()} == {
        'master': ['frame__master__left', 'frame__master__mullion1'],
        'dining': ['frame__dining__top']}


def texture_fixture():
    ids = ['master', 'guest', 'bedroom_3', 'living', 'dining', 'kitchen', 'bath', 'balcony']
    plan = {'windows': [{'window_id': i, 'room_id': i} for i in ids]}
    records, objects = [], {}
    for wid in ids:
        image = NS(has_data=True, size=[2560, 1706], packed_file=object())
        node = NS(type='TEX_IMAGE', image=image)
        shader = NS(type='BSDF_PRINCIPLED')
        link = NS(from_node=node, to_node=shader, to_socket=NS(name='Base Color'))
        mat = NS(use_nodes=True, node_tree=NS(nodes=[node, shader], links=[link]))
        objects[wid] = NS(hide_render=False, material_slots=[NS(material=mat)])
        records.append({'window_id': wid, 'room_id': wid, 'object': wid})
    return NS(data=NS(objects=objects)), plan, {'persistent': True, 'records': records}


def test_texture_coverage_includes_every_room_and_checks_packed_images():
    bpy, plan, receipt = texture_fixture()
    audit = windows.audit_window_scenery(bpy, plan, receipt)
    assert audit['complete'] and audit['expected_count'] == audit['textured_count'] == 8
    assert audit['packed_count'] == 8
    assert set(audit['window_ids']) == {w['window_id'] for w in plan['windows']}


def test_reopened_packed_image_is_loaded_before_data_check():
    class LazyImage:
        has_data = False
        packed_file = object()

        @property
        def size(self):
            self.has_data = True
            return [2560, 1706]

    bpy, plan, receipt = texture_fixture()
    bpy.data.objects['master'].material_slots[0].material.node_tree.nodes[0].image = LazyImage()
    assert windows.audit_window_scenery(bpy, plan, receipt)['packed_count'] == 8


@pytest.mark.parametrize('failure', ['missing_bedroom', 'duplicate_dining', 'unpacked_kitchen', 'disconnected_balcony', 'hidden_guest'])
def test_incomplete_window_delivery_cannot_be_reported_as_complete(failure):
    bpy, plan, receipt = texture_fixture()
    if failure == 'missing_bedroom':
        receipt['records'] = [r for r in receipt['records'] if r['window_id'] != 'bedroom_3']
    elif failure == 'duplicate_dining':
        receipt['records'].append(next(r for r in receipt['records'] if r['window_id'] == 'dining'))
    elif failure == 'unpacked_kitchen':
        bpy.data.objects['kitchen'].material_slots[0].material.node_tree.nodes[0].image.packed_file = None
    elif failure == 'disconnected_balcony':
        bpy.data.objects['balcony'].material_slots[0].material.node_tree.links = []
    elif failure == 'hidden_guest':
        bpy.data.objects['guest'].hide_render = True
    with pytest.raises(ValueError):
        windows.audit_window_scenery(bpy, plan, receipt)
