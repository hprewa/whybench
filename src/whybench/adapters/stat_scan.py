"""Baseline 3: a plain significance scan. No model.

Every value of every dimension, and every pair of values from two dimensions,
is tested: is this week's KPI for the segment far from its own history, in
units of its own week-to-week spread? The threshold is Bonferroni-corrected
for the number of segments tested. The most extreme significant segment is
named; if none is significant the answer is "nothing unusual".

It does not look at the calendar, the change log or data completeness.
"""
import itertools
import statistics

ALPHA = 0.05
MIN_WEEKS = 12
MIN_WEEKLY_WEIGHT = 30


def _series(task, columns):
    m = task.meta
    num, den = m["kpi"]["numerator"], m["kpi"]["denominator"]
    rows = task.db.execute(
        f"SELECT {', '.join(columns)}, "
        f"CAST((julianday({m['date_column']}) - julianday(?) + 0.5) / 7 AS INTEGER) AS wk, "
        f"SUM({num}), SUM({den or num}) FROM {m['table']} GROUP BY {', '.join(columns)}, wk",
        (m["history"]["start"],))
    out = {}
    for row in rows:
        key, (wk, n, d) = row[:len(columns)], row[len(columns):]
        if d:
            out.setdefault(key, {})[wk] = (n / d if den else n, d)
    return out


def _t_quantile(z, df):
    """Student t quantile from the normal quantile z (Cornish-Fisher expansion)."""
    return (z + (z ** 3 + z) / (4 * df) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * df ** 2)
            + (3 * z ** 7 + 19 * z ** 5 + 17 * z ** 3 - 15 * z) / (384 * df ** 3))


def solve(task):
    m = task.meta
    last = m["history"]["weeks"]
    dims = m["dimensions"]
    related = {frozenset(pair) for pair in m["hierarchies"].items()}
    column_sets = [(c,) for c in dims] + [
        pair for pair in itertools.combinations(dims, 2) if frozenset(pair) not in related]
    tested = []
    for columns in column_sets:
        for key, weeks in _series(task, columns).items():
            history = [weeks[w] for w in range(last) if w in weeks]
            if last not in weeks or len(history) < MIN_WEEKS:
                continue
            if statistics.mean(d for _, d in history) < MIN_WEEKLY_WEIGHT:
                continue
            values = [v for v, _ in history]
            sd = statistics.stdev(values)
            if sd > 0:
                n = len(values)
                # A new week against n past weeks: a t statistic with n - 1 degrees of freedom.
                t = (weeks[last][0] - statistics.mean(values)) / (sd * (1 + 1 / n) ** 0.5)
                tested.append((abs(t), t, dict(zip(columns, key)), n - 1))
    w = m["window"]
    numbers = []
    if not tested:
        return {"verdict": "nothing_unusual", "causes": [], "numbers": numbers,
                "explanation": "No segment had enough history to test."}
    q = statistics.NormalDist().inv_cdf(1 - ALPHA / (2 * len(tested)))
    significant = [t for t in tested if t[0] >= _t_quantile(q, t[3])]
    # Coarse before fine: a single-dimension segment is preferred to a pair.
    simplest = min((len(t[2]) for t in significant), default=0)
    if not significant:
        return {"verdict": "nothing_unusual", "causes": [], "numbers": numbers,
                "explanation": f"No segment of {len(tested)} tested passed the corrected threshold."}
    size, z, filters, _ = max((t for t in significant if len(t[2]) == simplest), key=lambda t: t[0])
    return {
        "verdict": "cause_found",
        "causes": [{"filters": filters, "direction": "up" if z > 0 else "down"}],
        "numbers": numbers,
        "explanation": f"{filters} is {z:+.1f} spreads from its history in the week of "
                       f"{w['start']} ({len(tested)} segments tested).",
    }
