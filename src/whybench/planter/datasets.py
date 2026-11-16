"""Real public datasets: where they come from, how they are prepared, what is documented.

`prepare` downloads the public files (once, into the data folder) and writes a
small SQLite file of daily counts. Nothing is redistributed: every user builds
the prepared file from the source, and the task hashes show they got the same.
"""
from __future__ import annotations

import csv
import io
import sqlite3
import urllib.request
import zipfile
from collections import Counter
from dataclasses import dataclass, field

from ..generators.engine import Kpi
from .plant import data_dir, prepared_path

USER_AGENT = "benchmark-data-fetch/0.1"

CENSUS_REGION = {}
for _region, _states in {
    "northeast": "CT ME MA NH RI VT NJ NY PA",
    "midwest": "IL IN MI OH WI IA KS MN MO NE ND SD",
    "south": "DE FL GA MD NC SC VA DC WV AL KY MS TN AR LA OK TX",
    "west": "AZ CO ID MT NV NM UT WY AK CA HI OR WA",
}.items():
    for _s in _states.split():
        CENSUS_REGION[_s] = _region


@dataclass(frozen=True)
class RealDataset:
    name: str
    short: str  # used in task ids
    title: str
    blurb: str
    table: str
    date_col: str
    dims: tuple  # (column, parent column or None)
    count: str
    rates: tuple
    kpis: tuple
    column_docs: dict
    source: str
    files: tuple  # (url, local name)
    preparer: object
    excluded: tuple = ()  # (start, end, what happened): documented events
    incidents: tuple = ()
    datasheet: dict = field(default_factory=dict)

    def columns(self):
        dim_cols = [c for name, parent in self.dims for c in ([parent, name] if parent else [name])]
        return [self.date_col] + dim_cols + [self.count] + list(self.rates)


def download(dataset, progress=print):
    folder = data_dir() / "raw" / dataset.name
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for url, name in dataset.files:
        path = folder / name
        if not (path.exists() and zipfile.is_zipfile(path)):
            progress(f"downloading {url}")
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=120) as resp, open(path, "wb") as out:
                while chunk := resp.read(1 << 20):
                    out.write(chunk)
        paths.append(path)
    return paths


def prepare(dataset, progress=print):
    """Download if needed, aggregate to daily counts, write the prepared SQLite file."""
    paths = download(dataset, progress)
    counts = dataset.preparer(paths, progress)
    out = prepared_path(dataset)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    conn = sqlite3.connect(out)
    cols = dataset.columns()
    n_text = len(cols) - 1 - len(dataset.rates)
    decl = ", ".join(f"{c} {'TEXT' if i < n_text else 'INTEGER'}" for i, c in enumerate(cols))
    conn.execute(f"CREATE TABLE {dataset.table} ({decl})")
    conn.executemany(f"INSERT INTO {dataset.table} VALUES ({', '.join('?' * len(cols))})",
                     (key + tuple(vals) for key, vals in sorted(counts.items())))
    conn.execute(f"CREATE INDEX idx_date ON {dataset.table} ({dataset.date_col})")
    conn.commit()
    n = conn.execute(f"SELECT COUNT(*), SUM({dataset.count}) FROM {dataset.table}").fetchone()
    conn.close()
    progress(f"{out}: {n[0]:,} rows covering {n[1]:,} {dataset.count}")
    return out


def _csv_rows(path):
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        with z.open(name) as raw:
            yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))


def _slug(text):
    return "_".join("".join(ch if ch.isalnum() else " " for ch in text.lower()).split())


# --- CFPB consumer complaints -------------------------------------------------------------

CFPB_YEARS = ("2014", "2015", "2016", "2017", "2018", "2019")
CFPB_TOP_COMPANIES = 12
# The product list was reorganised in April 2017; these groups hold across the change.
CFPB_PRODUCTS = [
    ("credit report", "credit_reporting"), ("mortgage", "mortgage"),
    ("debt collection", "debt_collection"), ("student loan", "student_loan"),
    ("credit card", "credit_card"), ("prepaid", "credit_card"),
    ("checking or savings", "bank_account"), ("bank account", "bank_account"),
    ("money transfer", "money_transfer"), ("virtual currency", "money_transfer"),
    ("loan", "consumer_loan"),
]


def _cfpb_product(text):
    low = text.lower()
    return next((group for key, group in CFPB_PRODUCTS if key in low), "other")


def _prepare_cfpb(paths, progress):
    kept, companies = [], Counter()
    for i, r in enumerate(_csv_rows(paths[0])):
        date = r["Date received"]
        if date[:4] not in CFPB_YEARS:
            continue
        state = r["State"] if r["State"] in CENSUS_REGION else "unknown"
        company = r["Company"]
        companies[company] += 1
        relief = r["Company response to consumer"].lower()
        kept.append((date, _cfpb_product(r["Product"]), company,
                     CENSUS_REGION.get(state, "unknown"), state.lower(),
                     _slug(r["Submitted via"]) or "unknown",
                     r["Timely response?"] == "Yes",
                     "relief" in relief))
        if i % 2_000_000 == 0:
            progress(f"  read {i:,} complaints")
    top = {c: _slug(c)[:28].rstrip("_") for c, _ in companies.most_common(CFPB_TOP_COMPANIES)}
    counts = {}
    for date, product, company, region, state, via, timely, relief in kept:
        key = (date, product, top.get(company, "other"), region, state, via)
        c = counts.setdefault(key, [0, 0, 0])
        c[0] += 1
        c[1] += timely
        c[2] += relief
    return counts


CFPB = RealDataset(
    name="cfpb_complaints",
    short="complaints",
    title="Consumer complaints about financial products (US)",
    blurb="Complaints received by the US Consumer Financial Protection Bureau, 2014 to 2019, "
          "one row per day and combination.",
    table="daily_complaints",
    date_col="date_received",
    dims=(("product", None), ("company", None), ("state", "region"), ("submitted_via", None)),
    count="complaints",
    rates=("timely_responses", "relief_responses"),
    kpis=(
        Kpi("complaint_volume", "Complaint volume", "total", "complaints"),
        Kpi("timely_response_rate", "Timely response rate", "ratio", "timely_responses",
            "complaints", "percent"),
        Kpi("relief_rate", "Share of complaints closed with relief", "ratio", "relief_responses",
            "complaints", "percent"),
    ),
    column_docs={
        "date_received": "Day the bureau received the complaints.",
        "product": "Product group the complaints are about.",
        "company": "Company complained about; the largest companies are named, the rest are 'other'.",
        "region": "US census region of the consumer's state.",
        "state": "Consumer's state. Each state is in one region.",
        "submitted_via": "Channel the complaints arrived through.",
        "complaints": "Complaints received.",
        "timely_responses": "Complaints the company answered within the deadline.",
        "relief_responses": "Complaints closed with monetary or non-monetary relief.",
    },
    source="Consumer Complaint Database, US Consumer Financial Protection Bureau "
           "(https://www.consumerfinance.gov/data-research/consumer-complaints/). "
           "A work of the US government, in the public domain.",
    files=(("https://files.consumerfinance.gov/ccdb/complaints.csv.zip", "complaints.csv.zip"),),
    preparer=_prepare_cfpb,
    excluded=(
        ("2016-09-08", "2016-10-31", "Wells Fargo unauthorised-accounts settlement and its aftermath"),
        ("2017-04-17", "2017-05-31", "The bureau reorganised its product categories and complaint form"),
        ("2017-09-07", "2017-11-30", "Equifax data breach announced on 7 September 2017"),
    ),
    incidents=(
        {"id": "equifax-breach-2017", "split": "dev", "family": "single",
         "title": "Equifax data breach, announced 7 September 2017",
         "source": "https://www.ftc.gov/enforcement/refunds/equifax-data-breach-settlement",
         "window_start": "2017-09-04", "kpi": "complaint_volume",
         "causes": [{"filters": {"company": "equifax_inc"}, "direction": "up",
                     "partial_alternatives": [{"product": "credit_reporting"}]}]},
        {"id": "wells-fargo-accounts-2016", "split": "test", "family": "single",
         "title": "Wells Fargo unauthorised accounts, consent order of 8 September 2016",
         "source": "https://www.consumerfinance.gov/about-us/newsroom/consumer-financial-protection-bureau-fines-wells-fargo-100-million-widespread-illegal-practice-secretly-opening-unauthorized-accounts/",
         "window_start": "2016-09-12", "kpi": "complaint_volume",
         "causes": [{"filters": {"company": "wells_fargo_company"}, "direction": "up",
                     "partial_alternatives": [{"product": "bank_account"}]}]},
    ),
    datasheet={
        "built": "Complaints dated 2014 to 2019 are counted per day, product group, company, "
                 "state and channel. Product names are grouped so the April 2017 category change "
                 "does not show as a break. Companies outside the 12 largest are pooled as 'other'.",
        "biases": "Complaints are self-reported and unverified. Volume reflects awareness of the "
                  "bureau and media coverage as well as company conduct. The public file is "
                  "updated daily and old complaints are occasionally added or withdrawn, so a "
                  "later download can differ slightly.",
        "not_for": "Judging any company's conduct, or estimating how common a problem is.",
    },
)

# --- US DOT airline on-time performance ---------------------------------------------------

BTS_MONTHS = [(2022, m) for m in range(6, 13)] + [(2023, m) for m in range(1, 13)] \
    + [(2024, m) for m in range(1, 8)]
BTS_TOP_AIRPORTS = 20
_BTS_FILE = "On_Time_Reporting_Carrier_On_Time_Performance_1987_present_{}_{}.zip"


def _dep_block(block):
    hour = int(block[:2]) if block[:2].isdigit() else 0
    return "early" if hour < 6 else "morning" if hour < 12 else "afternoon" if hour < 18 else "evening"


def _prepare_bts(paths, progress):
    raw, airports = {}, Counter()
    for path in paths:
        progress(f"  reading {path.name}")
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            with z.open(name) as fh:
                reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8", newline=""))
                head = next(reader)
                date, carrier, origin, state, block, late, cancelled = (
                    head.index(c) for c in ("FlightDate", "Reporting_Airline", "Origin",
                                            "OriginState", "DepTimeBlk", "ArrDel15", "Cancelled"))
                for r in reader:
                    airport = r[origin].lower()
                    key = (r[date], r[carrier].lower(), CENSUS_REGION.get(r[state], "other"),
                           airport, _dep_block(r[block]))
                    c = raw.setdefault(key, [0, 0, 0])
                    c[0] += 1
                    c[1] += r[late] == "0.00"
                    c[2] += r[cancelled] == "1.00"
                    airports[airport] += 1
    top = {a for a, _ in airports.most_common(BTS_TOP_AIRPORTS)}
    counts = {}
    for (date, carrier, region, airport, block), c in raw.items():
        key = (date, carrier, region, airport if airport in top else f"other_{region}", block)
        t = counts.setdefault(key, [0, 0, 0])
        for i in range(3):
            t[i] += c[i]
    return counts


BTS = RealDataset(
    name="airline_on_time",
    short="flights",
    title="US domestic airline on-time performance",
    blurb="Scheduled domestic flights by the larger US airlines, June 2022 to July 2024, "
          "one row per day and combination.",
    table="daily_flights",
    date_col="flight_date",
    dims=(("carrier", None), ("origin_airport", "origin_region"), ("departure_block", None)),
    count="flights",
    rates=("on_time_arrivals", "cancelled_flights"),
    kpis=(
        Kpi("on_time_rate", "On-time arrival rate", "ratio", "on_time_arrivals", "flights", "percent"),
        Kpi("cancellation_rate", "Cancellation rate", "ratio", "cancelled_flights", "flights",
            "percent"),
        Kpi("flights_scheduled", "Flights scheduled", "total", "flights"),
    ),
    column_docs={
        "flight_date": "Day of the scheduled departure.",
        "carrier": "Reporting airline, by its two-letter code.",
        "origin_region": "US census region of the origin airport.",
        "origin_airport": "Origin airport code; the busiest airports are named, the rest are "
                          "pooled per region. Each airport is in one region.",
        "departure_block": "Scheduled departure time: early (before 6am), morning, afternoon, evening.",
        "flights": "Scheduled flights.",
        "on_time_arrivals": "Flights that arrived less than 15 minutes late.",
        "cancelled_flights": "Flights that were cancelled.",
    },
    source="Reporting Carrier On-Time Performance, Bureau of Transportation Statistics, US "
           "Department of Transportation (https://www.transtats.bts.gov/). "
           "A work of the US government, in the public domain.",
    files=tuple(("https://transtats.bts.gov/PREZIP/" + _BTS_FILE.format(y, m), _BTS_FILE.format(y, m))
                for y, m in BTS_MONTHS),
    preparer=_prepare_bts,
    excluded=(
        ("2022-12-21", "2022-12-31", "Winter storm Elliott and the Southwest Airlines scheduling collapse"),
        ("2023-01-09", "2023-01-15", "FAA NOTAM system outage and nationwide ground stop on 11 January 2023"),
        ("2024-07-19", "2024-07-28", "CrowdStrike software outage; Delta Air Lines took days to recover"),
    ),
    incidents=(
        {"id": "southwest-december-2022", "split": "dev", "family": "single",
         "title": "Southwest Airlines scheduling collapse, late December 2022",
         "source": "https://www.transportation.gov/briefing-room/dot-penalizes-southwest-airlines-140-million-2022-holiday-meltdown",
         "window_start": "2022-12-26", "kpi": "cancellation_rate",
         "causes": [{"filters": {"carrier": "wn"}, "direction": "up"}]},
        {"id": "delta-crowdstrike-2024", "split": "test", "family": "single",
         "title": "CrowdStrike outage of 19 July 2024 and Delta Air Lines' slow recovery",
         "source": "https://www.transportation.gov/briefing-room/us-department-transportation-opens-investigation-delta-air-lines",
         "window_start": "2024-07-15", "kpi": "cancellation_rate",
         # The outage hit several airlines on 19 July; Delta alone took days to recover. Its
         # regional subsidiary Endeavor (9E), Allegiant (G4) and Spirit (NK) also stand out in
         # the data, so naming them is accepted but not required.
         "causes": [{"filters": {"carrier": "dl"}, "direction": "up",
                     "partial_alternatives": [{"origin_airport": "atl"}]},
                    {"filters": {"carrier": "9e"}, "direction": "up", "optional": True},
                    {"filters": {"carrier": "g4"}, "direction": "up", "optional": True},
                    {"filters": {"carrier": "nk"}, "direction": "up", "optional": True}]},
    ),
    datasheet={
        "built": "Flights from June 2022 to July 2024 are counted per day, airline, origin "
                 "airport and departure block. Airports outside the 20 busiest are pooled per "
                 "census region.",
        "biases": "Covers only the larger US carriers that must report, and only domestic "
                  "flights. Weather drives much of the day-to-day movement and is not in the data. "
                  "Regional partners report under their own codes, not the brand they fly for.",
        "not_for": "Ranking airlines, or any claim about flights outside the period.",
    },
)

DATASETS = {d.name: d for d in (CFPB, BTS)}
