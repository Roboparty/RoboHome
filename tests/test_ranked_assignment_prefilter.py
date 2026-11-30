"""The metadata prefilter in the pair search decides exactly like the normal selection step: same function, same rejections,
only earlier. Blocked pairs are still avoided and exceptions still surface."""
import collections
import unittest

from support_selection_progress import ranked_assignment


def hits(*ids):
    return dict(ranked_assets=[dict(asset_id=i) for i in ids])


def run(blocked, check=None, parent=('p1', 'p2', 'p3'), child=('c1', 'c2', 'c3'), excluded=(), by_need_excluded=None):
    by_need = dict(P=hits(*parent), C=hits(*child))
    return ranked_assignment(by_need, {}, {}, {}, set(excluded), collections.defaultdict(set, by_need_excluded or {}),
                             blocked, candidate_check=check)


class Prefilter(unittest.TestCase):
    # endpoints are searched in sorted order: C first, then P
    ALL_P_WITH_C1 = [('P', 'p1', 'C', 'c1'), ('P', 'p2', 'C', 'c1'), ('P', 'p3', 'C', 'c1')]

    def test_without_a_check_the_first_unblocked_pair_in_rank_order_wins(self):
        self.assertEqual(run([('P', 'p1', 'C', 'c1')]), dict(C='c1', P='p2'))

    def test_a_failing_candidate_is_skipped_and_the_next_in_rank_order_is_taken(self):
        check = lambda eid, hit: 'bad' if (eid, hit['asset_id']) == ('C', 'c1') else None
        self.assertEqual(run([('P', 'p1', 'C', 'c1')], check), dict(C='c2', P='p1'))

    def test_the_check_is_asked_in_rank_order_and_does_not_change_the_order(self):
        seen = []
        def check(eid, hit):
            seen.append((eid, hit['asset_id']))
            return None
        self.assertEqual(run([('P', 'p1', 'C', 'c1'), ('P', 'p1', 'C', 'c2')], check), dict(C='c1', P='p2'))
        self.assertEqual(seen[0], ('C', 'c1'))

    def test_when_every_candidate_of_one_endpoint_fails_there_is_no_assignment(self):
        for failing in ('C', 'P'):
            check = lambda eid, hit, failing=failing: 'bad' if eid == failing else None
            self.assertIsNone(run([('P', 'p1', 'C', 'c1')], check), failing)

    def test_an_exception_in_the_check_is_not_swallowed(self):
        def check(eid, hit):
            raise RuntimeError('precheck broke')
        with self.assertRaises(RuntimeError):
            run([('P', 'p1', 'C', 'c1')], check)

    def test_excluded_assets_never_enter_the_domain_with_or_without_a_check(self):
        for check in (None, lambda eid, hit: None):
            self.assertEqual(run([('P', 'p2', 'C', 'c1')], check, excluded={'p1'}), dict(C='c1', P='p3'))
            self.assertEqual(run(self.ALL_P_WITH_C1, check, by_need_excluded={'C': {'c2'}}), dict(C='c3', P='p1'))

    def test_the_decision_with_a_never_rejecting_check_equals_the_decision_without_one(self):
        blocked = [('P', 'p1', 'C', 'c1'), ('P', 'p2', 'C', 'c1'), ('P', 'p2', 'C', 'c2')]
        self.assertEqual(run(blocked, lambda e, h: None), run(blocked))


if __name__ == '__main__':
    unittest.main()
