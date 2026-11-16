"""Domain-neutral generator for daily KPI fact tables.

A domain is described as data (dimensions, one count, rates and means that hang
off the count, KPIs). The engine turns a domain, a seed and a list of effects
into rows. Nothing here knows about any particular analysis tool.

Noise has three layers, all switched by the noise level:
  * a shock shared by everything in a week,
  * a shock per dimension value per week,
  * a jitter per cell per day,
on top of counting noise (Poisson counts, binomial successes), which is always on.

The same seed gives the same noise with or without effects, so a faulted dataset
and its clean twin differ only by the fault.
"""
from __future__ import annotations

import datetime as dt
import itertools
import math
import random
from dataclasses import dataclass, field

# (shared weekly, per dimension value weekly, per cell daily), on the logit/log scale
NOISE_LEVELS = {
    "counting": (0.0, 0.0, 0.0),
    "mild": (0.03, 0.05, 0.04),
    "heavy": (0.09, 0.15, 0.12),
}
VOLUME_LEVELS = {"normal": 1.0, "low": 0.2}
TINY_WEIGHT = 0.01  # dimension values below this share are "tiny base" values
PERIOD_LENGTH_WEEKS = 4


@dataclass(frozen=True)
class Dim:
    name: str
    values: dict  # value -> share of volume
    parent: str | None = None
    parent_map: dict | None = None  # value -> parent value

    def columns(self):
        return [self.parent, self.name] if self.parent else [self.name]

    def parent_values(self):
        return sorted(set(self.parent_map.values())) if self.parent else []


@dataclass(frozen=True)
class Rate:
    """A count of successes out of the domain's main count."""
    name: str
    base: float
    period_end_shift: float = 0.0  # logit units


@dataclass(frozen=True)
class Mean:
    """A per-unit quantity, stored as a total over the main count."""
    name: str
    base: float
    cv: float
    period_end_shift: float = 0.0  # log units


@dataclass(frozen=True)
class Kpi:
    name: str
    label: str
    kind: str  # "ratio" or "total"
    numerator: str
    denominator: str | None = None
    unit: str = "count"  # "percent", "seconds" or "count"

    def public(self):
        sql = (f"SUM({self.numerator}) * 1.0 / SUM({self.denominator})"
               if self.kind == "ratio" else f"SUM({self.numerator})")
        return {"name": self.name, "label": self.label, "kind": self.kind,
                "numerator": self.numerator, "denominator": self.denominator,
                "unit": self.unit, "sql": sql}


@dataclass(frozen=True)
class Domain:
    name: str
    title: str
    table: str
    date_col: str
    count: str
    base_per_day: float
    dims: tuple
    kpis: tuple
    rates: tuple = ()
    means: tuple = ()
    dow: tuple = (1, 1, 1, 1, 1, 1, 1)
    period_end_volume: float = 1.0
    events: dict = field(default_factory=dict)  # column -> description templates
    column_docs: dict = field(default_factory=dict)
    blurb: str = ""
    source: str = ""  # for real data: where it came from and its licence

    def dim_columns(self):
        return [c for d in self.dims for c in d.columns()]

    def measure_columns(self):
        return [self.count] + [r.name for r in self.rates] + [m.name for m in self.means]

    def columns(self):
        return [self.date_col] + self.dim_columns() + self.measure_columns()

    def kpi(self, name):
        return next(k for k in self.kpis if k.name == name)

    def driver(self, kpi):
        """Which generated quantity a fault moves to move this KPI."""
        if kpi.kind == "total":
            if kpi.numerator != self.count:
                raise ValueError("total KPIs must be over the main count")
            return ("volume", None)
        if any(r.name == kpi.numerator for r in self.rates):
            return ("rate", kpi.numerator)
        return ("mean", kpi.numerator)

    def hierarchy(self):
        return {d.name: {"parent": d.parent, "map": dict(d.parent_map)}
                for d in self.dims if d.parent}

    def segments(self, kind):
        """(column, value) pairs that can carry a fault. kind: flat, parent, child."""
        out = []
        for d in self.dims:
            if kind == "parent" and d.parent:
                out += [(d.parent, v) for v in d.parent_values()]
            elif (kind == "child" and d.parent) or (kind == "flat" and not d.parent):
                out += [(d.name, v) for v, w in d.values.items() if w >= TINY_WEIGHT]
        return out

    def tiny_segments(self):
        return [(d.name, v) for d in self.dims for v, w in d.values.items() if w < TINY_WEIGHT]


@dataclass(frozen=True)
class Config:
    seed: int
    noise: str
    window_start: dt.date  # a Monday
    volume: str = "normal"
    history_weeks: int = 26
    period_ends: bool = True  # False for real data, which has no planted period-end pattern

    @property
    def first_date(self):
        return self.window_start - dt.timedelta(days=7 * self.history_weeks)

    @property
    def window_end(self):
        return self.window_start + dt.timedelta(days=6)

    @property
    def n_weeks(self):
        return self.history_weeks + 1

    def week_start(self, w):
        return self.first_date + dt.timedelta(days=7 * w)

    def period_end_flags(self):
        return [self.period_ends and is_period_end(self.week_start(w))
                for w in range(self.n_weeks)]


@dataclass
class Effect:
    """A planted change: every cell matching `filters`, on dates start..end."""
    filters: dict
    start: dt.date
    end: dt.date
    vol_factor: float = 1.0
    deltas: dict = field(default_factory=dict)  # measure -> additive shift, natural units


def is_period_end(week_start):
    return (week_start.toordinal() // 7) % PERIOD_LENGTH_WEEKS == 0


def _logit(p):
    return math.log(p / (1 - p))


def _sigmoid(x):
    return 1 / (1 + math.exp(-x))


_small = random.Random()


def _poisson(lam, z, sub):
    if lam <= 0:
        return 0
    if lam >= 30:
        return max(0, round(lam + math.sqrt(lam) * z))
    _small.seed(sub)
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= _small.random()
        if p <= limit:
            return k
        k += 1


def _binomial(n, p, z, sub):
    if n <= 0:
        return 0
    var = n * p * (1 - p)
    if var >= 9:
        return min(n, max(0, round(n * p + math.sqrt(var) * z)))
    _small.seed(sub)
    return _small.binomialvariate(n, p)


def generate(domain, cfg, effects=()):
    """Return rows as tuples in `domain.columns()` order."""
    rng = random.Random(cfg.seed)
    sg, sd, sc = NOISE_LEVELS[cfg.noise]
    n_weeks = cfg.n_weeks
    dependents = [("rate", r) for r in domain.rates] + [("mean", m) for m in domain.means]
    names = ["__volume__"] + [m.name for _, m in dependents]

    # Dataset-level draws. The order is fixed, so a seed always gives the same dataset.
    shares = {}
    for d in domain.dims:
        raw = {v: w * math.exp(rng.gauss(0, 0.15)) for v, w in d.values.items()}
        total = sum(raw.values())
        shares[d.name] = {v: x / total for v, x in raw.items()}
    col_values = []
    for d in domain.dims:
        if d.parent:
            col_values.append((d.parent, d.parent_values()))
        col_values.append((d.name, list(d.values)))
    level = {}
    for kind, m in dependents:
        scale = 0.3 if kind == "rate" else 0.12
        for col, vals in col_values:
            for v in vals:
                level[(m.name, col, v)] = rng.gauss(0, scale)
    trend = {n: rng.gauss(0, 0.002) for n in names}
    gshock = {n: [rng.gauss(0, sg) for _ in range(n_weeks)] for n in names}
    dshock = {(n, col, v): [rng.gauss(0, sd) for _ in range(n_weeks)]
              for n in names for col, vals in col_values for v in vals}

    cells = list(itertools.product(*[list(d.values) for d in domain.dims]))
    cell_keys, cell_cols, cell_base = [], [], []
    for cell in cells:
        keys, cols, logvol = [], [], math.log(domain.base_per_day * VOLUME_LEVELS[cfg.volume])
        for d, v in zip(domain.dims, cell):
            if d.parent:
                keys.append((d.parent, d.parent_map[v]))
                cols.append(d.parent_map[v])
            keys.append((d.name, v))
            cols.append(v)
            logvol += math.log(shares[d.name][v])
        cell_keys.append(keys)
        cell_cols.append(tuple(cols))
        cell_base.append(logvol)
    cell_level = [{m.name: sum(level[(m.name, c, v)] for c, v in keys) for _, m in dependents}
                  for keys in cell_keys]
    cell_effects = []
    for keys in cell_keys:
        kd = dict(keys)
        cell_effects.append([e for e in effects
                             if all(kd.get(c) == v for c, v in e.filters.items())])

    r = random.Random()
    rows = []
    for w in range(n_weeks):
        pe = is_period_end(cfg.week_start(w))
        week_term = [{n: trend[n] * w + gshock[n][w] + sum(dshock[(n, c, v)][w] for c, v in keys)
                      for n in names} for keys in cell_keys]
        for dd in range(7):
            day_i = 7 * w + dd
            date = cfg.first_date + dt.timedelta(days=day_i)
            iso = date.isoformat()
            log_dow = math.log(domain.dow[date.weekday()])
            for ci in range(len(cells)):
                r.seed((cfg.seed << 28) ^ (day_i << 14) ^ ci)
                zs = [r.gauss(0, 1) for _ in range(2 * len(names))]
                sub = r.getrandbits(32)
                active = [e for e in cell_effects[ci] if e.start <= date <= e.end]
                wt = week_term[ci]
                lam = math.exp(cell_base[ci] + log_dow + wt["__volume__"] + sc * zs[0]
                               + (math.log(domain.period_end_volume) if pe else 0.0))
                for e in active:
                    lam *= e.vol_factor
                n = _poisson(lam, zs[1], sub)
                if n == 0:
                    continue
                out = [n]
                for i, (kind, m) in enumerate(dependents, start=1):
                    x = (cell_level[ci][m.name] + wt[m.name] + sc * zs[2 * i]
                         + (m.period_end_shift if pe else 0.0))
                    shift = sum(e.deltas.get(m.name, 0.0) for e in active)
                    if kind == "rate":
                        p = min(0.995, max(0.005, _sigmoid(_logit(m.base) + x) + shift))
                        out.append(_binomial(n, p, zs[2 * i + 1], sub + i))
                    else:
                        mu = max(1.0, m.base * math.exp(x) + shift)
                        out.append(max(0, round(n * mu + math.sqrt(n) * m.cv * mu * zs[2 * i + 1])))
                rows.append((iso,) + cell_cols[ci] + tuple(out))
    return rows


def write_db(conn, domain, cfg, rows, events=()):
    """Write the fact table, the calendar and (if the domain has one) the change log."""
    cols = domain.columns()
    n_dims = 1 + len(domain.dim_columns())
    decl = ", ".join(f"{c} {'TEXT' if i < n_dims else 'INTEGER'}" for i, c in enumerate(cols))
    conn.execute(f"CREATE TABLE {domain.table} ({decl})")
    conn.executemany(
        f"INSERT INTO {domain.table} VALUES ({', '.join('?' * len(cols))})", rows)
    conn.execute(f"CREATE INDEX idx_{domain.table}_date ON {domain.table} ({domain.date_col})")
    conn.execute("CREATE TABLE calendar (date TEXT, week_start TEXT, is_period_end_week INTEGER)")
    cal, flags = [], cfg.period_end_flags()
    for w in range(cfg.n_weeks):
        ws = cfg.week_start(w)
        for dd in range(7):
            cal.append(((ws + dt.timedelta(days=dd)).isoformat(), ws.isoformat(), int(flags[w])))
    conn.executemany("INSERT INTO calendar VALUES (?, ?, ?)", cal)
    if not domain.events:
        conn.commit()
        return
    conn.execute("CREATE TABLE change_log (event_id TEXT, event_date TEXT, scope_column TEXT, "
                 "scope_value TEXT, description TEXT)")
    conn.executemany("INSERT INTO change_log VALUES (?, ?, ?, ?, ?)",
                     [(e["event_id"], e["date"], e["column"], e["value"], e["description"])
                      for e in events])
    conn.commit()
