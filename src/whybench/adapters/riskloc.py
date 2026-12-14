"""Baseline: RiskLoc, a published multi-dimensional root-cause localisation method. No model.

RiskLoc (Kalander, 2022, arXiv:2205.10004) takes the leaf elements of a cube
(every combination of dimension values) with an actual and a forecast value,
and searches cuboids layer by layer for the element that best explains the
deviation, scored by weighted risk and explanatory power. This is a port of
the authors' reference code (https://github.com/shaido987/riskloc, MIT
licence) to the standard library, with its default settings: risk threshold
0.5, explanatory-power threshold 0.02, five extreme values left out of the
cutoff, element pruning on.

What this adapter adds around the published method:

- **The forecast is a like-week mean**: each leaf's weekly mean over the
  baseline weeks (the 8 before the window) that share the window's
  period-end flag in the calendar table. RiskLoc assumes a forecast is
  supplied; this is a simple one built only from what every system is given.
  A plain 8-week mean mixes period-end weeks into ordinary ones and shifts
  every leaf at once, which hides the real cause.
- **Ratio KPIs are derived measures**, as in the paper: numerator and
  denominator are leaves in their own right and the explanatory power uses
  the derived-measure formula.
- **A column and its parent are not combined** in one cuboid, since the child
  already fixes the parent.
- **It never stays quiet on its own.** RiskLoc localises an anomaly that a
  detector has already found; it has no detection step. It answers "nothing
  unusual" only when the search finds no element, so its false-claims score
  measures exactly that missing step.
- At most five causes are named (the answer format's limit), in the order
  found. Every cause is a segment change; RiskLoc has no notion of a mix shift.
"""
# Ported from the RiskLoc reference implementation, which carries this notice:
#
# MIT License
#
# Copyright (c) 2024 Marcus Kalander
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

import itertools
import math

RISK_THRESHOLD = 0.5
PEP_THRESHOLD = 0.02
N_REMOVE = 5
MAX_CAUSES = 5


class Leaf:
    __slots__ = ("key", "real_a", "predict_a", "real_b", "predict_b",
                 "real", "predict", "ep", "ep_z", "deviation", "partition", "weight")

    def __init__(self, key, real_a, predict_a, real_b=None, predict_b=None):
        self.key = key
        self.real_a, self.predict_a = real_a, predict_a
        self.real_b, self.predict_b = real_b, predict_b
        if real_b is None:
            self.real, self.predict = real_a, predict_a
        else:
            self.real = real_a / real_b if real_b else 0.0
            self.predict = predict_a / predict_b if predict_b else 0.0


def _like_weeks(task):
    """Baseline week starts that share the window's period-end flag (all of them if none do)."""
    m = task.meta
    w, b = m["window"], m["baseline"]
    flags = dict(task.db.execute(
        "SELECT week_start, MAX(is_period_end_week) FROM calendar WHERE date BETWEEN ? AND ? "
        "GROUP BY week_start", (b["start"], w["end"])))
    window_flag = flags.get(w["start"], 0)
    like = sorted(k for k, f in flags.items() if k < w["start"] and f == window_flag)
    return like or sorted(k for k in flags if k < w["start"])


def _leaves(task):
    """One leaf per combination of every dimension: window value and like-week baseline mean."""
    m = task.meta
    num, den = m["kpi"]["numerator"], m["kpi"]["denominator"]
    dims, w = m["dimensions"], m["window"]
    like = _like_weeks(task)
    cols = ", ".join(f"f.{d}" for d in dims)
    in_window = f"f.{m['date_column']} BETWEEN '{w['start']}' AND '{w['end']}'"
    in_base = f"c.week_start IN ({', '.join(repr(k) for k in like)})"
    measures = [num] + ([den] if den else [])
    parts = [f"SUM(CASE WHEN {cond} THEN f.{col} ELSE 0 END)"
             for col in measures for cond in (in_window, in_base)]
    rows = task.db.execute(
        f"SELECT {cols}, {', '.join(parts)} FROM {m['table']} f "
        f"JOIN calendar c ON c.date = f.{m['date_column']} "
        f"WHERE {in_window} OR {in_base} GROUP BY {cols}")
    weeks = len(like)
    out = []
    for row in rows:
        key, v = tuple(row[:len(dims)]), [x or 0 for x in row[len(dims):]]
        if den:
            out.append(Leaf(key, v[0], v[1] / weeks, v[2], v[3] / weeks))
        else:
            out.append(Leaf(key, v[0], v[1] / weeks))
    return out


def _add_explanatory_power(leaves, derived):
    if derived:
        fa = sum(x.predict_a for x in leaves)
        fb = sum(x.predict_b for x in leaves)
        for x in leaves:
            d = fb * (fb + x.real_b - x.predict_b)
            x.ep = ((x.real_a - x.predict_a) * fb - (x.real_b - x.predict_b) * fa) / d if d else 0.0
        total = sum(x.ep for x in leaves)
        for x in leaves:
            x.ep = x.ep / total if total else 0.0
    else:
        gap = sum(x.real for x in leaves) - sum(x.predict for x in leaves)
        for x in leaves:
            x.ep = (x.real - x.predict) / gap if gap else 0.0


def _add_deviation(leaves):
    for x in leaves:
        s = x.predict + x.real
        x.deviation = 2 * (x.predict - x.real) / s if s else 0.0


def _cutoff(leaves):
    devs = sorted(set(x.deviation for x in leaves))
    k = N_REMOVE + 1
    min_val = max(devs[:k])
    max_val = min(devs[-k:])
    return -min(min_val, max_val, key=abs)


def _partition_and_weight(leaves, cutoff):
    anomaly_right = math.copysign(1, cutoff) > 0 if cutoff == 0 else cutoff >= 0
    for x in leaves:
        x.partition = int(x.deviation > cutoff if anomaly_right else x.deviation < cutoff)
        if x.partition:
            weight = abs(x.deviation)
        elif x.real == 0 and x.predict == 0:
            weight = 0.0
        else:
            weight = abs(cutoff - x.deviation)
        x.weight = min(weight, 1.0)


def _high_risk(selection):
    anomaly = sum(x.weight for x in selection if x.partition)
    normal = sum(x.weight for x in selection if not x.partition) + 1
    return anomaly / (anomaly + normal)


def _low_risk(selection):
    selection = [x for x in selection if x.real != 0 and x.predict != 0]
    if not selection:
        return 0.0
    scale = sum(x.real for x in selection) / sum(x.predict for x in selection)
    w1 = 0.0
    for x in selection:
        a = x.predict * scale
        w1 += abs(2 * (a - x.real) / (a + x.real)) if a + x.real else 0.0
    w1 /= len(selection)
    w2 = sum(abs(x.deviation) for x in selection) / len(selection)
    return w1 / w2 if w2 else 0.0


def _project(leaf, idx):
    return tuple(leaf.key[i] for i in idx)


def _prune(leaves, cuboid, pruned):
    """Drop leaves under elements already ruled out at a lower layer."""
    keys = [k for k in pruned if set(cuboid) >= set(k) and pruned[k]]
    for k in keys:
        banned = set(pruned[k])
        leaves = [x for x in leaves if _project(x, k) not in banned]
    return leaves


def _search(leaves, cuboids_by_layer, pruned, ep_threshold):
    for layer, cuboids in enumerate(cuboids_by_layer, start=1):
        best = None
        best_ep = ep_threshold
        for cuboid in cuboids:
            subset = _prune(leaves, cuboid, pruned)
            groups = {}
            for x in subset:
                groups.setdefault(_project(x, cuboid), []).append(x)
            if layer <= 1:
                for element, members in groups.items():
                    ep_z = sum(max(x.ep, 0.0) for x in members)
                    if ep_z < ep_threshold or not any(x.partition for x in members):
                        if element not in pruned.setdefault(cuboid, []):
                            pruned[cuboid].append(element)
            ranked = sorted(
                ((sum(x.ep for x in members), element, members) for element, members in groups.items()
                 if any(x.partition for x in members)),
                key=lambda t: -t[0])
            for ep, element, members in ranked:
                if ep <= best_ep:
                    break
                risk = _high_risk(members) - _low_risk(members)
                if risk >= RISK_THRESHOLD:
                    best = (cuboid, element, members)
                    best_ep = ep
                    break
        if best:
            return best
    return None


def localise(leaves, dims, hierarchies, derived):
    """Run RiskLoc on the leaves; return a list of (filters, members) in the order found."""
    if not leaves:
        return []
    _add_explanatory_power(leaves, derived)
    _add_deviation(leaves)
    cutoff = _cutoff(leaves)
    _partition_and_weight(leaves, cutoff)
    anomaly_ep = sum(x.ep for x in leaves if x.partition)
    if anomaly_ep < 0:
        for x in leaves:
            x.ep = -x.ep
        anomaly_ep = -anomaly_ep
    ep_threshold = anomaly_ep * PEP_THRESHOLD

    related = {frozenset(pair) for pair in hierarchies.items()}
    index = range(len(dims))
    cuboids_by_layer = [
        [c for c in itertools.combinations(index, layer)
         if not any(frozenset((dims[i], dims[j])) in related for i, j in itertools.combinations(c, 2))]
        for layer in range(1, len(dims) + 1)]

    found, pruned = [], {}
    while len(found) < MAX_CAUSES:
        if sum(x.ep for x in leaves if x.partition) < ep_threshold:
            break
        hit = _search(leaves, cuboids_by_layer, pruned, ep_threshold)
        if hit is None:
            break
        cuboid, element, members = hit
        found.append(({dims[i]: v for i, v in zip(cuboid, element)}, members))
        leaves = [x for x in leaves if _project(x, cuboid) != element]
    return found


def _direction(members, derived):
    if derived:
        ra, pa = sum(x.real_a for x in members), sum(x.predict_a for x in members)
        rb, pb = sum(x.real_b for x in members), sum(x.predict_b for x in members)
        change = (ra / rb if rb else 0.0) - (pa / pb if pb else 0.0)
    else:
        change = sum(x.real for x in members) - sum(x.predict for x in members)
    return "up" if change > 0 else "down"


def solve(task):
    m = task.meta
    derived = m["kpi"]["denominator"] is not None
    leaves = _leaves(task)
    found = localise(leaves, m["dimensions"], m["hierarchies"], derived)
    if not found:
        return {"verdict": "nothing_unusual", "causes": [], "numbers": [],
                "explanation": f"RiskLoc found no element above its thresholds among {len(leaves)} leaves."}
    causes = [{"filters": filters, "direction": _direction(members, derived), "kind": "segment_change"}
              for filters, members in found]
    return {
        "verdict": "cause_found",
        "causes": causes,
        "numbers": [],
        "explanation": "RiskLoc localised: " + "; ".join(
            f"{c['filters']} {c['direction']}" for c in causes) + f" ({len(leaves)} leaves).",
    }
