import csv
import io
import datetime
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from app import create_app
from app.config import Config
from app.queries.fixture_backend import FixtureBackend
from app.queries.oracle_backend import OracleBackend, MeasurementWindowTimeout
from app.run_chart_cache import RunChartCache


class TestConfig(Config):
    AUTH_ENABLED = False
    DATA_BACKEND = "fixture"
    PRODUCT_FAMILIES = ("S32",)
    MAX_ROW_CAP = 5
    ARRAY_CHART_MAX_POINTS = 3
    RUN_CHART_CACHE_SECS = 0


class ImprovementsTests(unittest.TestCase):
    def setUp(self):
        start = datetime.datetime(2026, 10, 30, 10)
        headers = [dict(TESTHEADERID=i, SERIALNUMBER="A" if i >= 10 else "SN"+str(i),
                        PRODUCTFAMILYNAME="S32", OPERATIONNAME="TEST", STARTTIME=(start+datetime.timedelta(seconds=i)).isoformat(),
                        ENDTIME=(start+datetime.timedelta(seconds=i+1)).isoformat(), RESULT="DONE" if i == 19 else "Failed") for i in range(20)]
        arrays = [dict(ARRAYDATAID=1, ARRAYPARAMETERID=11, TESTHEADERSTEPID=123, PRODUCTFAMILYNAME="S32", PARAMETERNAME="Current", UNITS="mA", ARRAYPOSITION=1, ARRAYVALUE="0;1;;3"),
                  dict(ARRAYDATAID=2, ARRAYPARAMETERID=12, TESTHEADERSTEPID=123, PRODUCTFAMILYNAME="S32", PARAMETERNAME="Power", UNITS="mW", ARRAYPOSITION=1, ARRAYVALUE="10;20;30"),
                  dict(ARRAYDATAID=3, ARRAYPARAMETERID=13, TESTHEADERSTEPID=124, PRODUCTFAMILYNAME="S32", PARAMETERNAME="Other step", ARRAYVALUE="1;2")]
        with patch("app.queries.fixture_backend._load", side_effect=lambda key: headers if key == "testheader" else arrays if key == "arraydata" else []):
            self.backend = FixtureBackend(TestConfig)
        with patch("app.get_backend", return_value=self.backend):
            self.client = create_app(TestConfig).test_client()
        self.period = "family=S32&date_from=2026-10-30T10:00:00&date_to=2026-10-30T11:00:00"

    def test_latest_serials_are_unique_before_limiting(self):
        response = self.client.get("/api/dashboard/latest?" + self.period)
        self.assertEqual(response.status_code, 200)
        rows = response.json["rows"]
        self.assertEqual(len(rows), 5)
        self.assertEqual([row["SERIALNUMBER"] for row in rows], ["A", "SN9", "SN8", "SN7", "SN6"])
        self.assertEqual(rows[0]["RESULT"], "DONE")
        self.assertEqual(set(rows[0]), {"SERIALNUMBER", "OPERATIONNAME", "STARTTIME", "CYCLETIME", "RESULT"})
        self.assertEqual(self.client.get("/api/dashboard/latest?"+self.period.replace("S32", "OTHER")).json["rows"], [])

    def test_oracle_latest_serials_pages_past_duplicate_runs(self):
        from app.queries.spec import QuerySpec
        backend = object.__new__(OracleBackend)
        backend.cfg, backend.schema = TestConfig, ""
        stamp = datetime.datetime(2026, 10, 30, 10)
        first = [dict(TESTHEADERID=i, STARTTIME=stamp, SERIALNUMBER="A", RESULT="DONE") for i in range(10,5,-1)]
        second = [dict(TESTHEADERID=i, STARTTIME=stamp, SERIALNUMBER="SN"+str(i), RESULT="PASS") for i in range(5,0,-1)]
        spec = QuerySpec(table_key="testheader", columns=["SERIALNUMBER", "RESULT"], date_column="STARTTIME",
                         date_from="2026-10-30T00:00:00", date_to="2026-10-30T23:00:00")
        with patch.object(backend, "_run", side_effect=[([], first), ([], second)]) as run:
            rows = backend.latest_serials(spec, 3)
        self.assertEqual([r["SERIALNUMBER"] for r in rows], ["A", "SN5", "SN4"])
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.args[1]["cursor_id"], 6)
        self.assertNotIn("NULLS LAST", run.call_args.args[0])
        self.assertNotIn("STARTTIME IS NULL", run.call_args.args[0])
        self.assertIn("scope_family_0", run.call_args.args[1])

    def test_cross_plot_preserves_positions_and_reports_mismatches(self):
        data = self.client.get("/api/explorer/steps/123/arrays/2?x_array_id=1").json
        self.assertTrue(data["length_mismatch"])
        self.assertEqual((data["x_count"], data["y_count"], data["total_points"]), (4, 3, 4))
        self.assertEqual(data["paired_points"], 2)
        self.assertTrue(data["sampled"])
        self.assertEqual(data["points"][0], {"x": 0.0, "y": 10.0})
        self.assertEqual(data["points"][-1], {"x": 3.0, "y": None})

    def test_cross_plot_csv_contains_all_raw_positions(self):
        response = self.client.get("/api/explorer/steps/123/arrays/2/csv?x_array_id=1")
        rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["X_RAWVALUE"], "0")
        self.assertEqual(rows[1]["Y_RAWVALUE"], "20")
        self.assertEqual(rows[2]["X_RAWVALUE"], "")
        self.assertEqual(rows[2]["Y_RAWVALUE"], "30")
        self.assertEqual(rows[3]["X_RAWVALUE"], "3")
        self.assertEqual(rows[3]["Y_RAWVALUE"], "")
        self.assertEqual(self.client.get("/api/explorer/steps/123/arrays/2?x_array_id=3").status_code, 404)
        self.assertEqual(self.client.get("/api/explorer/steps/123/arrays/2/csv?x_array_id=bad").status_code, 400)

    def test_yield_raw_export_retains_runs_filters_and_limit_notice(self):
        response = self.client.get("/api/yield/raw.csv?" + self.period)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["X-Result-Capped"], "true")
        rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 5)
        self.assertEqual([int(row["TESTHEADERID"]) for row in rows], [19,18,17,16,15])
        self.assertTrue(all(row["SERIALNUMBER"] == "A" for row in rows))
        self.assertEqual(self.client.get("/api/yield/raw.csv").status_code, 400)
        self.assertEqual(self.client.get("/api/yield/raw.csv?"+self.period.replace("11:00:00", "09:00:00")).status_code, 400)

    def test_partial_measurements_survive_a_later_timeout(self):
        backend = object.__new__(OracleBackend)
        backend.cfg, backend.schema = TestConfig, ""
        row = dict(STARTTIME=datetime.datetime(2026,10,30,10), SERIALNUMBER="A", VALUEMEAN=1.23456789, RESULT="DONE", OPERATIONNAME="TEST", OPERATIONSTEPNAME="STEP")
        filters = dict(family="S32", part="1", operation="TEST", step="STEP", _explorer=True, _latest=True,
                       date_from="2026-10-30T00:00:00", date_to="2026-10-30T11:00:00")
        with patch.object(backend, "_latest_measurement_rows", side_effect=MeasurementWindowTimeout([row])):
            result = backend.param_series(filters, "VALUE", 5, limit=5)
        self.assertTrue(result["partial"])
        self.assertFalse(result.get("timed_out", False))
        self.assertEqual(result["points"][0]["value"], 1.23456789)
        self.assertIn("time budget", result["warning"])


class RunChartCacheTests(unittest.TestCase):
    def test_cache_copies_data_expires_and_does_not_cache_partial(self):
        cache = RunChartCache(30)
        calls = []
        def produce():
            calls.append(1)
            return {"points": [{"value": 1}]}
        with patch("app.run_chart_cache.time.monotonic", return_value=0):
            data, age = cache.get("one", produce)
            self.assertIsNone(age)
            data["points"][0]["value"] = 999
        with patch("app.run_chart_cache.time.monotonic", return_value=1):
            data, age = cache.get("one", produce)
            self.assertEqual(data["points"][0]["value"], 1)
            self.assertEqual(age, 1)
        with patch("app.run_chart_cache.time.monotonic", return_value=31):
            cache.get("one", produce)
        self.assertEqual(len(calls), 2)
        cache.get("partial", lambda: {"partial": True, "points": []})
        self.assertNotIn("partial", cache.cache)

    def test_identical_concurrent_requests_share_production(self):
        cache = RunChartCache(30)
        started, release = threading.Event(), threading.Event()
        calls = []
        def produce():
            calls.append(1); started.set(); release.wait(3)
            return {"points": [{"value": 1}]}
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(cache.get, "same", produce)
            self.assertTrue(started.wait(2))
            second = executor.submit(cache.get, "same", produce)
            release.set()
            self.assertEqual(first.result()[0], second.result()[0])
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
