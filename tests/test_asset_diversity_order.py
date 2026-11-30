import unittest

from asset_diversity_order import diversify_ranked


def hits(*ids):
    return [dict(asset_id=i) for i in ids]


def order(rows):
    return [r['asset_id'] for r in rows]


class Diversify(unittest.TestCase):
    def test_a_used_best_hit_moves_behind_the_unused_runner_ups(self):
        self.assertEqual(order(diversify_ranked(hits('a', 'b', 'c', 'd'), {'a'}, 'bed')), ['b', 'c', 'a', 'd'])

    def test_nothing_used_nothing_changes(self):
        self.assertEqual(order(diversify_ranked(hits('a', 'b', 'c'), set(), 'bed')), ['a', 'b', 'c'])

    def test_chairs_of_one_table_keep_matching(self):
        self.assertEqual(order(diversify_ranked(hits('a', 'b', 'c'), {'a'}, 'dining_chair')), ['a', 'b', 'c'])

    def test_only_the_top_few_are_reordered(self):
        self.assertEqual(order(diversify_ranked(hits('a', 'b', 'c', 'd', 'e'), {'a', 'b', 'c'}, 'bed')), ['a', 'b', 'c', 'd', 'e'])
        self.assertEqual(order(diversify_ranked(hits('a', 'b', 'c', 'd', 'e'), {'a', 'b'}, 'bed')), ['c', 'a', 'b', 'd', 'e'])

    def test_a_single_hit_is_kept_even_when_used(self):
        self.assertEqual(order(diversify_ranked(hits('a'), {'a'}, 'bed')), ['a'])

    def test_two_beds_in_a_row_get_two_assets(self):
        ranked, used, picks = hits('a', 'b', 'c'), set(), []
        for _ in range(3):
            first = diversify_ranked(ranked, used, 'bed')[0]['asset_id']
            picks.append(first)
            used.add(first)
        self.assertEqual(picks, ['a', 'b', 'c'])


if __name__ == '__main__':
    unittest.main()
