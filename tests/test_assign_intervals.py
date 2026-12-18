from datetime import datetime, timedelta
from itertools import combinations_with_replacement, count, islice
from operator import itemgetter
from unittest import TestCase

from more_itertools import assign_intervals


class AssignIntervalsTests(TestCase):
    def test_empty(self):
        self.assertEqual(list(assign_intervals(iter(()))), [])

    def test_adjacent_intervals_reuse_one_slot(self):
        bookings = [(0, 1), (1, 2), (2, 3), (5, 6)]
        self.assertEqual(
            list(assign_intervals(bookings)), [(b, 0) for b in bookings]
        )

    def test_duplicate_intervals_get_distinct_slots(self):
        bookings = [(7, 10)] * 4 + [(10, 15)] * 2
        result = assign_intervals(iter(bookings))
        self.assertEqual([r[1] for r in result], [0, 1, 2, 3, 0, 1])

    def test_lowest_free_slot_wins_over_earliest_finish(self):
        bookings = [(1, 5), (2, 3), (2, 4), (6, 9), (6, 10)]
        result = assign_intervals(bookings)
        self.assertEqual([r[1] for r in result], [0, 1, 2, 0, 1])

    def test_nested_bookings(self):
        bookings = [(0, 10), (1, 8), (2, 4), (5, 7), (8, 9), (9, 12)]
        result = assign_intervals(bookings)
        self.assertEqual([r[1] for r in result], [0, 1, 2, 2, 1, 1])

    def test_keys_need_no_payload_order(self):
        # Identical endpoints must not force dictionaries to be comparable.
        jobs = [
            {'start': 1, 'end': 3, 'topic': 'photos'},
            {'start': 1, 'end': 3, 'topic': 'music'},
            {'start': 2, 'end': 5, 'topic': 'design'},
            {'start': 3, 'end': 4, 'topic': 'video'},
        ]
        pairs = assign_intervals(jobs, key=itemgetter('start', 'end'))
        for (actual, index), job, slot in zip(
            pairs, jobs, [0, 1, 2, 0], strict=True
        ):
            self.assertIs(actual, job)
            self.assertEqual(index, slot)

    def test_datetime_endpoints(self):
        first = datetime(2024, 2, 28, 23, 40)
        step = timedelta(minutes=15)
        appointments = [
            (first, first + 2 * step),
            (first + step, first + 3 * step),
            (first + 2 * step, first + 3 * step),
        ]
        result = assign_intervals(appointments)
        self.assertEqual([r[1] for r in result], [0, 1, 0])

    def test_key_is_lazy_and_runs_once_per_booking(self):
        data = count()
        calls = []

        def bounds(i):
            calls.append(i)
            return i, i + 3

        result = assign_intervals(data, key=bounds)
        self.assertEqual(calls, [])
        self.assertEqual(
            list(islice(result, 5)),
            [(0, 0), (1, 1), (2, 2), (3, 0), (4, 1)],
        )
        self.assertEqual(calls, list(range(5)))
        self.assertEqual(next(data), 5)

    def test_rejects_invalid_interval_when_reached(self):
        for invalid in [(2, 2), (3, 2)]:
            stream = iter([(1, 5), invalid, (6, 7)])
            result = assign_intervals(stream)
            self.assertEqual(next(result), ((1, 5), 0))
            with self.assertRaisesRegex(ValueError, 'positive'):
                next(result)
            self.assertEqual(next(stream), (6, 7))

    def test_rejects_out_of_order_start(self):
        result = assign_intervals([(2, 5), (3, 7), (1, 9)])
        self.assertEqual(next(result), ((2, 5), 0))
        self.assertEqual(next(result), ((3, 7), 1))
        with self.assertRaisesRegex(ValueError, 'sorted'):
            next(result)

    def test_error_from_key_propagates(self):
        data = iter([{'start': 0}, {'start': 2, 'end': 3}])
        with self.assertRaises(KeyError):
            next(assign_intervals(data, key=itemgetter('start', 'end')))
        self.assertEqual(next(data)['start'], 2)

    def test_against_overlap_oracle(self):
        # All short schedules on a four-point timeline, including
        # simultaneous starts, simultaneous finishes, and duplicate jobs.
        choices = [(a, b) for a in range(4) for b in range(a + 1, 5)]
        for size in range(1, 6):
            for jobs in combinations_with_replacement(choices, size):
                assigned = list(assign_intervals(iter(jobs)))
                self.assertEqual([job for job, _ in assigned], list(jobs))
                for i, ((start, _), slot) in enumerate(assigned):
                    occupied = {
                        other_slot
                        for (_, end), other_slot in assigned[:i]
                        if start < end
                    }
                    expected = next(k for k in count() if k not in occupied)
                    self.assertEqual(slot, expected, (jobs, i))
                peak = max(sum(a <= t < b for a, b in jobs) for t in range(4))
                self.assertEqual(
                    len({slot for _, slot in assigned}), peak, jobs
                )

    def test_unsorted_ends_do_not_affect_input_order(self):
        # Changing the order of intervals with equal starts must
        # change their allocation order without globally sorting them.
        for jobs in (
            [(1, 8), (1, 4), (1, 6), (4, 9)],
            [(1, 4), (1, 8), (1, 6), (4, 9)],
        ):
            with self.subTest(jobs=jobs):
                result = list(assign_intervals(jobs))
                self.assertEqual(result[-1], ((4, 9), jobs.index((1, 4))))
                self.assertEqual([x for x, _ in result], jobs)
