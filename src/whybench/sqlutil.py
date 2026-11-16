"""KPI arithmetic over a task database. Shared by the generator, the grader and the baselines.

`meta` is the public task record (task.json).
"""
import re

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def where_clause(meta, filters=None, start=None, end=None):
    parts, params = [], []
    for col, val in (filters or {}).items():
        if not _IDENT.match(col) or col not in meta["dimensions"]:
            raise ValueError(f"unknown dimension: {col!r}")
        parts.append(f"{col} = ?")
        params.append(val)
    if start is not None:
        parts.append(f"{meta['date_column']} >= ?")
        params.append(str(start))
    if end is not None:
        parts.append(f"{meta['date_column']} <= ?")
        params.append(str(end))
    return (" WHERE " + " AND ".join(parts)) if parts else "", params


def kpi_value(conn, meta, kpi, filters=None, start=None, end=None):
    """The KPI over a segment and a date range. None when there is no data."""
    where, params = where_clause(meta, filters, start, end)
    num, den = kpi["numerator"], kpi.get("denominator")
    sel = f"SUM({num}), SUM({den})" if den else f"SUM({num}), 1"
    n, d = conn.execute(f"SELECT {sel} FROM {meta['table']}{where}", params).fetchone()
    if n is None or not d:
        return None
    return n / d if den else n


def weekly_series(conn, meta, kpi, filters=None):
    """{week index: (value, weight)}; week 0 is the first history week.

    The weight is the denominator for ratios and the value itself for totals.
    """
    where, params = where_clause(meta, filters)
    num, den = kpi["numerator"], kpi.get("denominator")
    sel = f"SUM({num}), SUM({den})" if den else f"SUM({num}), SUM({num})"
    sql = (f"SELECT CAST((julianday({meta['date_column']}) - julianday(?) + 0.5) / 7 AS INTEGER) "
           f"AS wk, {sel} FROM {meta['table']}{where} GROUP BY wk")
    out = {}
    for wk, n, d in conn.execute(sql, [meta["history"]["start"]] + params):
        if n is None or not d:
            continue
        out[wk] = (n / d if den else n, d)
    return out


def baseline_value(conn, meta, kpi, filters=None):
    """The KPI over the baseline weeks; totals are given per week."""
    b = meta["baseline"]
    v = kpi_value(conn, meta, kpi, filters, b["start"], b["end"])
    if v is None:
        return None
    return v if kpi.get("denominator") else v / b["weeks"]


def window_value(conn, meta, kpi, filters=None):
    w = meta["window"]
    return kpi_value(conn, meta, kpi, filters, w["start"], w["end"])
