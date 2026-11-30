"""Plain tables carry no semantic front requirement; asymmetric furniture keeps it."""
import unittest
from functional_front_policy import requires_qualified_front, direction_optional


def need(role, request=None, eid="e"):
    return requires_qualified_front(request or {"relations": []}, {"entity_id": eid, "role": role})


class TablesDirectionPolicy(unittest.TestCase):
    def test_plain_tables_need_no_front(self):
        for role in ("side_table", "coffee_table", "dining_table"):
            self.assertFalse(need(role), role)
            self.assertTrue(direction_optional({"relations": []}, {"entity_id": "e", "role": role}))

    def test_table_as_subject_of_in_front_of_needs_no_front(self):
        request = {"relations": [{"subject": "e", "object": "sofa", "kind": "in_front_of"}]}
        self.assertFalse(need("coffee_table", request))

    def test_table_named_by_faces_relation_keeps_requirement(self):
        request = {"relations": [{"subject": "sofa", "object": "e", "kind": "in_front_of"}]}
        self.assertTrue(need("coffee_table", request))
        request = {"relations": [{"subject": "e", "object": "tv", "kind": "faces"}]}
        self.assertTrue(need("side_table", request))

    def test_explicit_front_requirement_is_not_overridden(self):
        request = {"furniture": [{"entity_id": "e", "front_required": True}], "relations": []}
        self.assertTrue(need("side_table", request))

    def test_operation_side_furniture_still_requires_front(self):
        for role in ("kitchen_counter", "cabinet", "wardrobe", "bookcase", "dresser", "nightstand",
                     "sofa", "bed", "refrigerator", "mirror", "shower", "desk", "vanity"):
            self.assertTrue(need(role), role)


if __name__ == "__main__":
    unittest.main()
