"""The RiskLoc port on small cubes whose answer is known."""
import itertools
import random
import unittest

from whybench.adapters.riskloc import Leaf, localise

DIMS = ["region", "carrier", "service"]
VALUES = {"region": ["north", "south", "east", "west"],
          "carrier": ["a", "b", "c", "d", "e"],
          "service": ["std", "exp", "eco"]}


def cube(real_of, predict=100.0):
    return [Leaf(key, real_of(dict(zip(DIMS, key))), predict)
            for key in itertools.product(*(VALUES[d] for d in DIMS))]


def ratio_cube(rate_of, volume=1000.0, base_rate=0.9):
    return [Leaf(key, rate_of(dict(zip(DIMS, key))) * volume, base_rate * volume, volume, volume)
            for key in itertools.product(*(VALUES[d] for d in DIMS))]


def jitter(r):
    # Small, seeded noise: RiskLoc's cutoff drops the five most extreme distinct
    # deviation scores, so the leaves must not share a handful of tied values.
    return random.Random("|".join(r.values())).uniform(0.97, 1.03)


class RiskLoc(unittest.TestCase):
    def test_single_value_drop_is_found(self):
        leaves = cube(lambda r: (40.0 if r["carrier"] == "c" else 100.0) * jitter(r))
        found = localise(leaves, DIMS, {}, derived=False)
        self.assertEqual([f for f, _ in found], [{"carrier": "c"}])

    def test_two_dimension_combination_is_found(self):
        leaves = cube(lambda r: (180.0 if (r["region"], r["service"]) == ("east", "exp") else 100.0)
                      * jitter(r))
        found = localise(leaves, DIMS, {}, derived=False)
        self.assertEqual([f for f, _ in found], [{"region": "east", "service": "exp"}])

    def test_two_separate_causes_are_both_found(self):
        def real(r):
            if r["carrier"] == "a":
                return 30.0
            if r["region"] == "west":
                return 30.0
            return 100.0 * jitter(r)
        found = [f for f, _ in localise(cube(real), DIMS, {}, derived=False)]
        # region = west covers 15 leaves and carrier = a 12, so west explains more and comes first,
        # even though the carrier cuboid is searched after the region cuboid.
        self.assertEqual(found, [{"region": "west"}, {"carrier": "a"}])

    def test_derived_measure(self):
        leaves = ratio_cube(lambda r: (0.5 if r["region"] == "south" else 0.9) * jitter(r))
        found = localise(leaves, DIMS, {}, derived=True)
        self.assertEqual([f for f, _ in found], [{"region": "south"}])

    def test_nothing_moved_finds_nothing(self):
        self.assertEqual(localise(cube(lambda r: 100.0), DIMS, {}, derived=False), [])

    def test_parent_and_child_are_not_combined(self):
        dims = ["region", "warehouse"]
        leaves = [Leaf((reg, f"{reg}-{i}"), 100.0 * (1 + 0.01 * i), 100.0)
                  for reg in ("north", "south") for i in range(6)]
        leaves[0].real = leaves[0].real_a = 20.0
        found = localise(leaves, dims, {"warehouse": "region"}, derived=False)
        for filters, _ in found:
            self.assertNotEqual(set(filters), {"region", "warehouse"})


if __name__ == "__main__":
    unittest.main()
