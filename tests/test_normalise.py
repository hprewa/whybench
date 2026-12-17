"""The grader reads a named segment the way a person would (audit issue 3).

Each confirmed grader bug found in the audit gets a regression case here.
"""
import sqlite3
import unittest

from whybench.grader.grade import grade
from whybench.grader.normalise import normalise_filters, resolve_column, resolve_value

HIER = {"warehouse": {"parent": "region", "map": {"leeds": "north", "bristol": "south"}}}
META = {
    "dimensions": ["region", "warehouse", "carrier", "service_level"],
    "table": "t", "date_column": "d",
    "kpis": [{"name": "rate", "numerator": "ok", "denominator": "n"}],
}
VOCAB = {"region": ["north", "south"], "warehouse": ["bristol", "leeds"],
         "carrier": ["swiftpost", "parcel_co", "parcelco_express"],
         "service_level": ["next_day", "standard"]}


def db():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (d TEXT, region TEXT, warehouse TEXT, carrier TEXT, "
                 "service_level TEXT, n INT, ok INT)")
    conn.executemany("INSERT INTO t VALUES (?,?,?,?,?,?,?)", [
        ("2026-01-05", "north", "leeds", "swiftpost", "next_day", 1000, 861),
        ("2026-01-05", "north", "leeds", "parcel_co", "standard", 1000, 861),
        ("2026-01-06", "south", "bristol", "parcelco_express", "standard", 500, 450)])
    return conn


def truth(filters, kind="segment_change", direction="down"):
    return {"id": "x", "verdict": "cause_found", "reason": None, "decoys": [], "hierarchy": HIER,
            "causes": [{"filters": filters, "kind": kind, "direction": direction,
                        "event_id": None}]}


def answer(filters, kind="segment_change", direction="down"):
    return {"verdict": "cause_found", "explanation": "",
            "causes": [{"filters": filters, "kind": kind, "direction": direction}]}


class Resolve(unittest.TestCase):
    def test_columns(self):
        self.assertEqual(resolve_column("Carrier", VOCAB), "carrier")
        self.assertEqual(resolve_column("t.carrier", VOCAB, "t"), "carrier")
        self.assertEqual(resolve_column("carriers", VOCAB), "carrier")
        self.assertEqual(resolve_column("Service Level", VOCAB), "service_level")
        self.assertIsNone(resolve_column("depot", VOCAB))

    def test_values(self):
        self.assertEqual(resolve_value("Swift Post", VOCAB["carrier"]), "swiftpost")
        self.assertEqual(resolve_value("SWIFT-POST", VOCAB["carrier"]), "swiftpost")
        self.assertEqual(resolve_value("next day", VOCAB["service_level"]), "next_day")
        self.assertEqual(resolve_value("Parcel Co", VOCAB["carrier"]), "parcel_co")
        self.assertIsNone(resolve_value("parcel", VOCAB["carrier"]))   # two values start so

    def test_all_means_no_filter(self):
        filters, notes = normalise_filters({"region": "All", "warehouse": "Leeds"}, VOCAB)
        self.assertEqual(filters, {"warehouse": "leeds"})
        self.assertEqual(len(notes), 2)


class Grading(unittest.TestCase):
    def setUp(self):
        self.conn = db()

    def tearDown(self):
        self.conn.close()

    def test_spelling_of_a_value_does_not_cost_credit(self):
        g = grade(answer({"Carrier": "Swift Post"}), truth({"carrier": "swiftpost"}), META, self.conn)
        self.assertEqual((g["outcome"], g["score"]), ("correct", 1.0))
        self.assertTrue(g["normalised"])

    def test_unknown_column_spelling_is_not_invalid(self):
        g = grade(answer({"Service Level": "Next Day"}), truth({"service_level": "next_day"}),
                  META, self.conn)
        self.assertTrue(g["valid"], g["errors"])
        self.assertEqual(g["score"], 1.0)

    def test_an_all_filter_is_dropped(self):
        g = grade(answer({"warehouse": "leeds", "carrier": "*"}), truth({"warehouse": "leeds"}),
                  META, self.conn)
        self.assertEqual(g["score"], 1.0)

    def test_case_and_spaces_of_kind_and_direction(self):
        g = grade(answer({"warehouse": "leeds"}, kind="Mix Shift", direction=" Down"),
                  truth({"warehouse": "leeds"}, kind="mix_shift"), META, self.conn)
        self.assertEqual(g["score"], 1.0)

    def test_ambiguous_value_is_not_guessed(self):
        g = grade(answer({"carrier": "parcel"}), truth({"carrier": "parcel_co"}), META, self.conn)
        self.assertEqual(g["score"], 0.0)
        self.assertEqual(g["near_misses"][0]["why"], "value not in the data")

    def test_wrong_direction_is_a_near_miss(self):
        g = grade(answer({"warehouse": "leeds"}, direction="up"), truth({"warehouse": "leeds"}),
                  META, self.conn)
        self.assertEqual(g["score"], 0.0)
        self.assertEqual([m["why"] for m in g["near_misses"]], ["right place, wrong kind or direction"])

    def test_value_under_the_wrong_column_is_a_near_miss(self):
        g = grade(answer({"region": "leeds"}), truth({"warehouse": "leeds"}), META, self.conn)
        whys = {m["why"] for m in g["near_misses"]}
        self.assertIn("true value named under another column", whys)

    def test_every_grade_explains_itself(self):
        g = grade(answer({"warehouse": "leeds"}), truth({"warehouse": "leeds"}), META, self.conn)
        text = " ".join(g["reasons"])
        self.assertIn("the right verdict is cause_found", text)
        self.assertIn("credit 1", text)
        g = grade({"verdict": "nothing_unusual", "explanation": ""}, truth({"warehouse": "leeds"}),
                  META, self.conn)
        self.assertIn("Named no cause: credit 0.", g["reasons"])


if __name__ == "__main__":
    unittest.main()
