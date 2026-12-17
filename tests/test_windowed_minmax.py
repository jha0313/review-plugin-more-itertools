from collections import Counter
from decimal import Decimal
from itertools import count, islice, product
from operator import itemgetter
from unittest import TestCase

from more_itertools import windowed_minmax


class WindowedMinmaxTests(TestCase):
    def test_no_partial_windows(self):
        self.assertEqual(list(windowed_minmax([], 1)), [])
        self.assertEqual(list(windowed_minmax('ab', 3)), [])
        self.assertEqual(list(windowed_minmax('abc', 3)), [('a', 'c')])

    def test_unit_window(self):
        values = [object(), object(), object()]
        self.assertEqual(
            list(windowed_minmax(iter(values), 1)), [(v, v) for v in values]
        )

    def test_invalid_size_before_iteration(self):
        def source():
            self.fail('unexpected input read')
            yield

        for n in (0, -1):
            with self.assertRaises(ValueError):
                windowed_minmax(source(), n)
        with self.assertRaises(TypeError):
            windowed_minmax(source(), 1.5)

    def test_index_protocol(self):
        class Width:
            def __index__(self):
                return 2

        self.assertEqual(
            list(windowed_minmax([4, 2, 3], Width())), [(2, 4), (2, 3)]
        )

    def test_first_equal_extreme_survives_until_expired(self):
        readings = [(1, 'a'), (1, 'b'), (4, 'c'), (4, 'd'), (2, 'e')]
        pairs = list(windowed_minmax(readings, 3, key=itemgetter(0)))
        expected = [(0, 2), (1, 2), (4, 2)]
        for actual, (low, high) in zip(pairs, expected, strict=True):
            self.assertIs(actual[0], readings[low])
            self.assertIs(actual[1], readings[high])

    def test_equal_keys_do_not_compare_payloads(self):
        readings = [{'value': 7} for _ in range(8)]
        pairs = windowed_minmax(readings, 4, key=itemgetter('value'))
        for i, (low, high) in enumerate(pairs):
            self.assertIs(low, readings[i])
            self.assertIs(high, readings[i])

    def test_input_and_key_are_lazy(self):
        calls = Counter()

        def key(value):
            calls[value] += 1
            return -value

        data = count()
        pairs = windowed_minmax(data, 4, key=key)
        self.assertEqual(calls, {})
        self.assertEqual(next(pairs), (3, 0))
        self.assertEqual(calls, Counter(range(4)))
        self.assertEqual(next(pairs), (4, 1))
        self.assertEqual(calls, Counter(range(5)))
        self.assertEqual(next(data), 5)

    def test_no_key_recomputation_after_expiration(self):
        calls = []

        def key(value):
            calls.append(value)
            return value % 5

        values = list(range(100))
        list(windowed_minmax(iter(values), 10, key=key))
        self.assertEqual(calls, values)

    def test_infinite_stream(self):
        result = windowed_minmax(count(10, -1), 3)
        self.assertEqual(
            list(islice(result, 4)), [(8, 10), (7, 9), (6, 8), (5, 7)]
        )

    def test_non_integral_keys(self):
        values = [Decimal(s) for s in ('-0.3', '1.4', '0.1', '0.05')]
        self.assertEqual(
            list(windowed_minmax(values, 3)),
            [(values[0], values[1]), (values[3], values[1])],
        )

    def test_exception_in_key_does_not_consume_extra_items(self):
        values = iter([2, 1, 0, 7])
        result = windowed_minmax(values, 2, key=lambda n: 1 / n)
        self.assertEqual(next(result), (2, 1))
        with self.assertRaises(ZeroDivisionError):
            next(result)
        self.assertEqual(next(values), 7)

    def test_against_min_and_max_on_all_short_windows(self):
        # Include ties, ascending and descending stretches, and short tails.
        for size in range(7):
            for values in product(range(3), repeat=size):
                for width in range(1, size + 2):
                    windows = (
                        values[i : i + width] for i in range(size - width + 1)
                    )
                    expected = [(min(w), max(w)) for w in windows]
                    self.assertEqual(
                        list(windowed_minmax(iter(values), width)),
                        expected,
                        (values, width),
                    )

    def test_comparison_count_is_linear(self):
        calls = 0

        class Reading:
            def __init__(self, value):
                self.value = value

            def __lt__(self, other):
                nonlocal calls
                calls += 1
                return self.value < other.value

        # Each queue can make at most one unsuccessful comparison per
        # insertion and one successful comparison per removal.
        data = [Reading(i % 113) for i in range(1000)]
        pairs = list(windowed_minmax(data, 200))
        self.assertEqual(len(pairs), 801)
        self.assertLessEqual(calls, 4 * len(data))
