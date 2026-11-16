"""Rates with 95% intervals."""
import math
import random

Z95 = 1.959964


def wilson(successes, n):
    if n == 0:
        return None, None
    p = successes / n
    denom = 1 + Z95 ** 2 / n
    centre = (p + Z95 ** 2 / (2 * n)) / denom
    half = Z95 * math.sqrt(p * (1 - p) / n + Z95 ** 2 / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def bootstrap(values, resamples=2000, seed=0):
    n = len(values)
    if n == 0:
        return None, None
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(resamples))
    return means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1]


def rate(values):
    """Mean of per-task values in [0, 1] with a 95% interval.

    Wilson when every value is 0 or 1; a bootstrap over tasks otherwise
    (part credit, or tasks averaged over repeat runs).
    """
    values = [float(v) for v in values]
    n = len(values)
    if n == 0:
        return {"value": None, "lo": None, "hi": None, "n": 0}
    if all(v in (0.0, 1.0) for v in values):
        lo, hi = wilson(sum(values), n)
    else:
        lo, hi = bootstrap(values)
    return {"value": sum(values) / n, "lo": lo, "hi": hi, "n": n}
