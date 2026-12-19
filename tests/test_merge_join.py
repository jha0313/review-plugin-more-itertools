from itertools import combinations_with_replacement, count, islice
from operator import itemgetter
from unittest import TestCase

from more_itertools import merge_join


class MergeJoinTests(TestCase):
    def test_many_to_many_preserves_both_orders(self):
        left = [(1, 'a'), (1, 'b'), (3, 'c')]
        right = [(1, 4), (1, 2), (3, 1)]
        self.assertEqual(
            list(merge_join(iter(left), iter(right), key=itemgetter(0))),
            [
                (left[0], right[0]),
                (left[0], right[1]),
                (left[1], right[0]),
                (left[1], right[1]),
                (left[2], right[2]),
            ],
        )

    def test_unhashable_keys_and_missing_payloads(self):
        a, b = ([1], None), ([2], None)
        missing = object()
        result = list(
            merge_join(
                [a, b], [b], key=itemgetter(0), how='left', fillvalue=missing
            )
        )
        self.assertEqual(result, [(a, missing), (b, b)])
        self.assertIs(result[0][0], a)
        self.assertIs(result[0][1], missing)

    def test_non_numeric_ordering(self):
        pairs = merge_join('aBC', 'AbD', key=str.lower, how='outer')
        self.assertEqual(
            list(pairs),
            [('a', 'A'), ('B', 'b'), ('C', None), (None, 'D')],
        )

    def test_empty_inputs(self):
        self.assertEqual(list(merge_join([], [], how='outer')), [])
        self.assertEqual(list(merge_join([], 'abc', how='left')), [])
        self.assertEqual(list(merge_join('abc', [], how='right')), [])
        self.assertEqual(
            list(merge_join([], 'aa', how='right')), [(None, 'a')] * 2
        )

    def test_eager_option_validation(self):
        with self.assertRaises(ValueError):
            merge_join([], [], how='full')

    def test_unsorted_streams(self):
        for left, right in (([2, 1], [2]), ([2], [2, 1])):
            with self.subTest(left=left):
                pairs = merge_join(left, right, how='outer')
                self.assertEqual(next(pairs), (2, 2))
                with self.assertRaisesRegex(ValueError, 'sorted'):
                    next(pairs)

    def test_late_error_in_kept_tail(self):
        pairs = merge_join([2, 3, 1], [], how='left')
        self.assertEqual(next(pairs), (2, None))
        self.assertEqual(next(pairs), (3, None))
        with self.assertRaises(ValueError):
            next(pairs)

    def test_key_called_once_for_each_consumed_item(self):
        calls = []

        def key(row):
            calls.append(row)
            return row[0]

        left = [(1, 'a'), (1, 'b'), (4, 'c')]
        right = [(1, 'd'), (2, 'e'), (5, 'f')]
        pairs = merge_join(left, right, key=key, how='outer')
        self.assertEqual(calls, [])
        list(pairs)
        self.assertCountEqual(calls, left + right)

    def test_two_unbounded_streams(self):
        result = merge_join(count(0, 2), count(0, 3))
        self.assertEqual(
            list(islice(result, 4)), [(0, 0), (6, 6), (12, 12), (18, 18)]
        )

    def test_infinite_left_run(self):
        result = merge_join(count(), [4, 5], key=lambda _: 0)
        self.assertEqual(list(islice(result, 3)), [(0, 4), (0, 5), (1, 4)])

    def test_against_materialized_reference(self):
        # Distinguish duplicate payloads even when their keys compare equal.
        inputs = [
            list(zip(keys, count()))
            for n in range(4)
            for keys in combinations_with_replacement(range(3), n)
        ]
        for a in inputs:
            for b in inputs:
                for mode in ('inner', 'left', 'right', 'outer'):
                    expected = []
                    for k in range(3):
                        xs = [x for x in a if x[0] == k]
                        ys = [y for y in b if y[0] == k]
                        if xs and ys:
                            expected.extend((x, y) for x in xs for y in ys)
                        elif mode in ('left', 'outer') and xs:
                            expected.extend((x, None) for x in xs)
                        elif mode in ('right', 'outer'):
                            expected.extend((None, y) for y in ys)
                    pairs = merge_join(a, b, how=mode, key=itemgetter(0))
                    self.assertEqual(list(pairs), expected, (a, b, mode))
