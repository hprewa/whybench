import datetime as dt
import random
import unittest

from whybench.generators.engine import Dim, Domain, Effect, Kpi, Rate
from whybench.grader.grade import cause_credit
from whybench.planter.plant import _spread, apply_effects

DOMAIN = Domain(
    name="toy", title="Toy", table="t", date_col="d", count="n", base_per_day=0,
    dims=(Dim("site", {"a": 0.5, "b": 0.5}),), rates=(Rate("ok", 0.5),),
    kpis=(Kpi("vol", "Volume", "total", "n"), Kpi("rate", "Rate", "ratio", "ok", "n")))
DAY = dt.date(2026, 1, 5)


def rows():
    # 40 rows in the window for each site: n = 10, ok = 8
    out = []
    for i in range(40):
        out.append((DAY.isoformat(), "a", 10, 8))
        out.append((DAY.isoformat(), "b", 10, 8))
    out.append(("2025-12-01", "a", 10, 8))  # outside the window
    return out


def totals(rs, site):
    hit = [r for r in rs if r[1] == site and r[0] == DAY.isoformat()]
    return sum(r[2] for r in hit), sum(r[3] for r in hit)


class ApplyEffects(unittest.TestCase):
    def effect(self, **kw):
        return Effect({"site": "a"}, DAY, DAY, **kw)

    def test_rate_shift_is_exact_and_local(self):
        out = apply_effects(DOMAIN, rows(), [self.effect(deltas={"ok": -0.25})], random.Random(1))
        self.assertEqual(totals(out, "a"), (400, 220))  # 0.80 -> 0.55 exactly
        self.assertEqual(totals(out, "b"), (400, 320))
        self.assertIn(("2025-12-01", "a", 10, 8), out)
        up = apply_effects(DOMAIN, rows(), [self.effect(deltas={"ok": 0.1})], random.Random(1))
        self.assertEqual(totals(up, "a"), (400, 360))

    def test_volume_cut_and_boost_are_exact(self):
        cut = apply_effects(DOMAIN, rows(), [self.effect(vol_factor=0.7)], random.Random(2))
        n, ok = totals(cut, "a")
        self.assertEqual(n, 280)
        self.assertAlmostEqual(ok / n, 0.8, delta=0.06)
        boost = apply_effects(DOMAIN, rows(), [self.effect(vol_factor=1.5)], random.Random(2))
        n, ok = totals(boost, "a")
        self.assertEqual(n, 600)
        self.assertAlmostEqual(ok / n, 0.8, delta=0.06)
        self.assertEqual(totals(boost, "b"), (400, 320))

    def test_counts_stay_valid(self):
        out = apply_effects(DOMAIN, rows(), [self.effect(vol_factor=0.3, deltas={"ok": -0.5})],
                            random.Random(3))
        self.assertTrue(all(0 <= r[3] <= r[2] and r[2] > 0 for r in out))

    def test_spread(self):
        picks = _spread(random.Random(0), [3, 0, 5], 8)
        self.assertEqual(picks, [3, 0, 5])
        self.assertEqual(sum(_spread(random.Random(0), [3, 0, 5], 4, replace=True)), 4)


class PartialAlternatives(unittest.TestCase):
    def test_documented_neighbour_gets_half_credit(self):
        true = {"filters": {"company": "x"}, "direction": "up", "kind": "segment_change",
                "partial_alternatives": [{"product": "credit"}]}
        named = lambda f, d="up": {"filters": f, "direction": d, "kind": "segment_change"}
        self.assertEqual(cause_credit(named({"company": "x"}), true, {}), 1.0)
        self.assertEqual(cause_credit(named({"product": "credit"}), true, {}), 0.5)
        self.assertEqual(cause_credit(named({"product": "credit"}, "down"), true, {}), 0.0)
        self.assertEqual(cause_credit(named({"product": "loans"}), true, {}), 0.0)


if __name__ == "__main__":
    unittest.main()
