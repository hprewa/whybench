"""Plants faults into copies of real data, and builds tasks from documented real events.

Real data is first prepared into the same shape the generators write: one fact
table of daily counts per combination of dimension values (see datasets.py).
A task takes 27 weeks of it. The fault library then plans exactly as it does
for synthetic data, and the plan is applied by editing counts in the rows.

A real week is used only if it looks quiet: no documented event nearby, and a
simple outlier check passes. Quiet-week tasks built this way carry "silver"
truth, because nobody can prove a real week was uneventful.
"""
from __future__ import annotations

import bisect
import datetime as dt
import os
import random
import sqlite3
import statistics
from pathlib import Path

from ..generators.engine import Config, Dim, Domain, Rate
from ..generators.faults import Infeasible, Plan, _cause
from ..sqlutil import weekly_series

HISTORY_WEEKS = 26
QUIET_HEADLINE_Z = 2.0
QUIET_SEGMENT_Z = 3.0
RECENT_WEEKS = 9  # a documented event this close to the window rules the window out


def data_dir():
    return Path(os.environ.get("WHYBENCH_DATA", "data"))


def prepared_path(dataset):
    return data_dir() / "prepared" / f"{dataset.name}.sqlite"


def load_slice(dataset, window_start):
    """Rows for the 26 weeks before the window and the window itself."""
    path = prepared_path(dataset)
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found. Run `whybench prepare {dataset.name}` first.")
    first = window_start - dt.timedelta(days=7 * HISTORY_WEEKS)
    last = window_start + dt.timedelta(days=6)
    conn = sqlite3.connect(path)
    rows = conn.execute(
        f"SELECT {', '.join(dataset.columns())} FROM {dataset.table} "
        f"WHERE {dataset.date_col} BETWEEN ? AND ? ORDER BY {', '.join(dataset.columns())}",
        (first.isoformat(), last.isoformat())).fetchall()
    conn.close()
    return rows


def date_range(dataset):
    conn = sqlite3.connect(prepared_path(dataset))
    lo, hi = conn.execute(
        f"SELECT MIN({dataset.date_col}), MAX({dataset.date_col}) FROM {dataset.table}").fetchone()
    conn.close()
    return dt.date.fromisoformat(lo), dt.date.fromisoformat(hi)


def candidate_windows(dataset):
    """Mondays with a full history before them and no documented event close by."""
    lo, hi = date_range(dataset)
    monday = lo + dt.timedelta(days=(7 - lo.weekday()) % 7 + 7 * HISTORY_WEEKS)
    out = []
    while monday + dt.timedelta(days=6) <= hi:
        recent = monday - dt.timedelta(days=7 * RECENT_WEEKS)
        window_end = monday + dt.timedelta(days=6)
        if not any(dt.date.fromisoformat(s) <= window_end and dt.date.fromisoformat(e) >= recent
                   for s, e, _ in dataset.excluded):
            out.append(monday)
        monday += dt.timedelta(days=7)
    return out


def slice_domain(dataset, rows):
    """Describe a slice the way a synthetic domain is described, with observed shares."""
    cols = dataset.columns()
    ni = cols.index(dataset.count)
    dims = []
    for name, parent in dataset.dims:
        ci = cols.index(name)
        totals, parent_map = {}, {}
        pi = cols.index(parent) if parent else None
        for r in rows:
            totals[r[ci]] = totals.get(r[ci], 0) + r[ni]
            if parent:
                parent_map[r[ci]] = r[pi]
        grand = sum(totals.values())
        dims.append(Dim(name, {v: t / grand for v, t in sorted(totals.items())},
                        parent=parent, parent_map=parent_map if parent else None))
    return Domain(name=dataset.name, title=dataset.title, blurb=dataset.blurb,
                  table=dataset.table, date_col=dataset.date_col, count=dataset.count,
                  base_per_day=0, dims=tuple(dims), kpis=dataset.kpis,
                  rates=tuple(Rate(r, 0.5) for r in dataset.rates),
                  column_docs=dataset.column_docs, source=dataset.source)


def _spread(rng, sizes, k, replace=False):
    """Share k picks over rows in proportion to `sizes`. Returns picks per row.

    Without replacement the picks are distinct units, so no row gets more than its size.
    """
    out = [0] * len(sizes)
    total = sum(sizes)
    if k <= 0 or total <= 0:
        return out
    edges, run = [], 0
    for size in sizes:
        run += size
        edges.append(run)
    picks = (rng.choices(range(total), k=k) if replace
             else rng.sample(range(total), min(k, total)))
    for unit in picks:
        out[bisect.bisect_right(edges, unit)] += 1
    return out


def apply_effects(domain, rows, effects, rng):
    """Apply planned effects to real rows by editing counts.

    The number of units changed is exact, so the segment moves by the planned
    amount; which units change is random. A volume factor below 1 removes units,
    above 1 adds units that succeed at their row's own rate. A rate shift turns
    failures into successes, or the reverse.
    """
    cols = domain.columns()
    ni = cols.index(domain.count)
    rate_idx = {r.name: cols.index(r.name) for r in domain.rates}
    rows = [list(r) for r in rows]
    for e in effects:
        match = [(cols.index(c), v) for c, v in e.filters.items()]
        start, end = e.start.isoformat(), e.end.isoformat()
        hit = [r for r in rows if start <= r[0] <= end and all(r[c] == v for c, v in match)]
        n = sum(r[ni] for r in hit)
        if n == 0:
            continue
        if e.vol_factor < 1:
            for r, gone in zip(hit, _spread(rng, [r[ni] for r in hit], round(n * (1 - e.vol_factor)))):
                for mi in rate_idx.values():
                    r[mi] -= _hypergeometric(rng, r[ni], r[mi], gone)
                r[ni] -= gone
        elif e.vol_factor > 1:
            extra = _spread(rng, [r[ni] for r in hit], round(n * (e.vol_factor - 1)), replace=True)
            for r, add in zip(hit, extra):
                for mi in rate_idx.values():
                    r[mi] += rng.binomialvariate(add, r[mi] / r[ni]) if add else 0
                r[ni] += add
        for measure, delta in e.deltas.items():
            mi = rate_idx[measure]
            n = sum(r[ni] for r in hit)
            flips = round(abs(delta) * n)
            if delta > 0:
                for r, k in zip(hit, _spread(rng, [r[ni] - r[mi] for r in hit], flips)):
                    r[mi] += k
            else:
                for r, k in zip(hit, _spread(rng, [r[mi] for r in hit], flips)):
                    r[mi] -= k
    return [tuple(r) for r in rows if r[ni] > 0]


def _hypergeometric(rng, n, successes, draws):
    """Successes among `draws` units taken without replacement from n."""
    if draws >= n:
        return successes
    if successes == 0 or draws == 0:
        return 0
    if n <= 60:
        return sum(1 for i in rng.sample(range(n), draws) if i < successes)
    return min(successes, draws, rng.binomialvariate(draws, successes / n))


def segment_z(ctx, filters):
    """How far the window sits from the segment's history, in spreads. None if too thin."""
    series = weekly_series(ctx.conn, ctx.meta, ctx.kpi.public(), filters)
    last = ctx.cfg.history_weeks
    history = [series[w][0] for w in range(last) if w in series]
    if last not in series or len(history) < last - 2:
        return None
    sd = statistics.stdev(history)
    return (series[last][0] - statistics.mean(history)) / sd if sd > 0 else None


def quiet_check(ctx):
    """The outlier check a real week must pass before it is used."""
    z = segment_z(ctx, {})
    if z is None or abs(z) >= QUIET_HEADLINE_Z:
        raise Infeasible("headline is not quiet")
    for kind in ("flat", "parent", "child"):
        for column, value in ctx.domain.segments(kind):
            z = segment_z(ctx, {column: value})
            if z is not None and abs(z) >= QUIET_SEGMENT_Z:
                raise Infeasible(f"{column}={value} is not quiet")


_NOT_QUIET = set()  # (dataset, window, kpi) known to fail the quiet check


def _allowed_kpis(dataset, subtype):
    from ..generators.build import NEEDS
    def kind(k):
        return "volume" if k.kind == "total" else "rate"
    return [k for k in dataset.kpis if subtype not in NEEDS or kind(k) in NEEDS[subtype]]


def real_attempt(recipe, task_id, rng):
    from ..generators.build import assemble
    from .datasets import DATASETS
    dataset = DATASETS[recipe["domain"]]
    incident = recipe.get("incident")
    if incident:
        spec = next(i for i in dataset.incidents if i["id"] == incident)
        window_start = dt.date.fromisoformat(spec["window_start"])
        kpi = next(k for k in dataset.kpis if k.name == spec["kpi"])
    else:
        window_start = rng.choice(candidate_windows(dataset))
        kpi = rng.choice(_allowed_kpis(dataset, recipe["subtype"]))
        if (dataset.name, window_start, kpi.name) in _NOT_QUIET:
            raise Infeasible("window is not quiet")
    cfg = Config(seed=rng.getrandbits(36), noise="real", window_start=window_start,
                 volume="real", history_weeks=HISTORY_WEEKS, period_ends=False)
    rows = load_slice(dataset, window_start)
    domain = slice_domain(dataset, rows)
    if incident:
        def planner(ctx, subtype):
            causes = []
            for c in spec["causes"]:
                cause = _cause(c["filters"], 1 if c["direction"] == "up" else -1, None)
                cause["partial_alternatives"] = c.get("partial_alternatives", [])
                cause["optional"] = c.get("optional", False)
                causes.append(cause)
            return Plan("cause_found", subtype, causes=causes, depth=1)
        bundle = assemble(domain, cfg, kpi, rows, None, recipe, task_id, rng,
                          track="real_incident", planner=planner)
        bundle["truth"]["incident"] = {k: spec[k] for k in ("id", "title", "source")}
        return bundle

    def precheck(ctx):
        try:
            quiet_check(ctx)
        except Infeasible:
            _NOT_QUIET.add((dataset.name, window_start, kpi.name))
            raise

    edit_rng = random.Random(cfg.seed)
    return assemble(domain, cfg, kpi, rows,
                    lambda effects: apply_effects(domain, rows, effects, edit_rng),
                    recipe, task_id, rng, track="real_planted", precheck=precheck)
