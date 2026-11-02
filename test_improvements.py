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
                        PRODUCTFAMILYNAME="S32", PARTNUMBER=22155421, OPERATIONNAME="TEST", STARTTIME=(start+datetime.timedelta(seconds=i)).isoformat(),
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
        self.assertEqual(rows[0]["PARTNUMBER"], 22155421)
        self.assertEqual(set(rows[0]), {"SERIALNUMBER", "PARTNUMBER", "OPERATIONNAME", "STARTTIME", "CYCLETIME", "RESULT"})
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

    def test_yield_raw_export_retains_all_runs_and_filters(self):
        response = self.client.get("/api/yield/raw.csv?" + self.period)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["X-Result-Capped"], "false")
        rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 20)
        self.assertEqual([int(row["TESTHEADERID"]) for row in rows], list(range(19,-1,-1)))
        self.assertEqual(sum(row["SERIALNUMBER"] == "A" for row in rows), 10)
        self.assertNotIn("X-Row-Limit", response.headers)
        response.close()
        self.assertEqual(self.client.get("/api/yield/raw.csv").status_code, 400)
        self.assertEqual(self.client.get("/api/yield/raw.csv?"+self.period.replace("11:00:00", "09:00:00")).status_code, 400)

    def test_yield_raw_export_exceeds_5000_rows(self):
        base = self.backend._data["testheader"][0]
        self.backend._data["testheader"] = [dict(base, TESTHEADERID=index) for index in range(6001)]
        response = self.client.get("/api/yield/raw.csv?"+self.period)
        rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 6001)
        self.assertEqual(int(rows[0]["TESTHEADERID"]), 6000)
        self.assertEqual(int(rows[-1]["TESTHEADERID"]), 0)
        self.assertEqual(response.content_length, len(response.data))
        self.assertIn("liteview_yield_test_runs.csv", response.headers["Content-Disposition"])
        response.close()

    def test_oracle_export_fetches_every_batch_without_row_cap(self):
        from unittest.mock import MagicMock
        from app.queries.spec import QuerySpec, Filter
        backend = object.__new__(OracleBackend)
        backend.cfg, backend.schema = TestConfig, "TDS"
        connection = MagicMock()
        cursor = connection.__enter__.return_value.cursor.return_value.__enter__.return_value
        cursor.description = [("TESTHEADERID",), ("PARTNUMBER",)]
        cursor.fetchmany.side_effect = [[(3,123),(2,123)], [(1,123)], []]
        spec = QuerySpec(table_key="testheader", filters=[Filter("PARTNUMBER", "eq", 123)],
                         date_column="STARTTIME", date_from="2026-10-30T10:00:00", sort_by="STARTTIME", sort_dir="desc")
        with patch.object(backend, "_connect", return_value=connection):
            self.assertEqual([r["TESTHEADERID"] for r in backend.iter_export_rows(spec, 2)], [3,2,1])
        sql, binds = cursor.execute.call_args.args
        self.assertNotIn("FETCH FIRST", sql)
        self.assertNotIn("cap", binds)
        self.assertEqual(binds["b1"], 123)
        self.assertIn("scope_family_0", binds)
        self.assertEqual(cursor.fetchmany.call_count, 3)
        cursor.fetchall.assert_not_called()
        self.assertTrue(connection.__exit__.called)
        self.assertTrue(connection.__enter__.return_value.cursor.return_value.__exit__.called)

    def test_yield_part_filter_matches_charts_and_raw_export(self):
        self.backend._data["testheader"][-1]["PARTNUMBER"] = 999
        query = self.period + "&part=999"
        matrix = self.client.get("/api/yield/matrix?"+query).json
        self.assertEqual(matrix["matrix"][0]["cells"][0]["total"], 1)
        self.assertEqual(matrix["matrix"][0]["cells"][0]["passed"], 1)
        self.assertEqual(self.client.get("/api/yield/pareto?"+query).json["total_failures"], 0)
        dashboard = self.client.get("/api/dashboard?"+query).json
        self.assertEqual(dashboard["first_pass_yield_by_op"][0]["units"], 1)
        response = self.client.get("/api/yield/raw.csv?"+query)
        rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["PARTNUMBER"], "999")
        self.assertEqual(response.headers["X-Result-Capped"], "false")
        response.close()
        self.assertEqual(self.client.get("/api/yield/matrix?"+self.period+"&part=888").json["matrix"], [])

    def test_run_chart_all_points_and_requested_count_ignore_grid_cap(self):
        from urllib.parse import urlencode
        base = dict(PARAMETERNAME="VALUE", PRODUCTFAMILYNAME="S32", PARTNUMBER=22155421,
                    OPERATIONNAME="TEST", OPERATIONSTEPNAME="STEP", STARTTIME="2026-10-30T10:00:00",
                    SERIALNUMBER="A", RESULT="DONE")
        self.backend._data["measurement"] = [dict(base, VALUEMEAN=index) for index in range(6001)]
        query = dict(parameter="VALUE", family="S32", part=22155421, operation="TEST", step="STEP",
                     date_from="2026-10-30T00:00:00", date_to="2026-10-30T23:00:00")
        data = self.client.get("/api/explorer/run-chart?"+urlencode(query)).json
        self.assertEqual(data["n"], 6001)
        self.assertTrue(data["all_points"])
        self.assertFalse(data["capped"])
        self.assertIsNone(data["cap"])
        self.assertEqual(data["six_sigma"]["n"], 6001)
        query.update(latest=1, limit=6001)
        data = self.client.get("/api/explorer/run-chart?"+urlencode(query)).json
        self.assertEqual(data["n"], 6001)
        self.assertEqual(data["requested_limit"], 6001)
        query.update(all=1, limit=1)
        data = self.client.get("/api/explorer/run-chart?"+urlencode(query)).json
        self.assertEqual(data["n"], 6001)
        self.assertTrue(data["all_points"])

    def test_oracle_uncapped_measurements_use_pages_without_total_limit(self):
        backend = object.__new__(OracleBackend)
        backend.cfg, backend.schema = TestConfig, ""
        stamp = datetime.datetime(2026,10,30,10)
        measurement = dict(STARTTIME=stamp, SERIALNUMBER="A", VALUEMEAN=1)
        with patch.object(backend, "_run", side_effect=[([], [dict(TESTHEADERID=1, STARTTIME=stamp)]), ([], [measurement])]) as run:
            rows = backend._latest_measurement_rows(dict(family="S32", part=1, operation="TEST", step="STEP",
                date_from="2026-10-30T09:00:00", date_to="2026-10-30T11:00:00"), "VALUE", None)
        self.assertEqual(len(rows), 1)
        sql, binds = run.call_args.args
        self.assertEqual(binds["remaining"], 1000)
        self.assertIn("FETCH FIRST :remaining", sql)
        with patch.object(backend, "_latest_measurement_rows", return_value=[measurement]) as fetch:
            result = backend.param_series(dict(_explorer=True, serial="A", date_from="2026-10-30T09:00:00",date_to="2026-10-30T11:00:00"), "VALUE", 5, fetch_all=True)
        self.assertIsNone(fetch.call_args.args[2])
        self.assertFalse(result["capped"])

    def test_uncapped_oracle_chart_continues_after_a_full_measurement_page(self):
        backend = object.__new__(OracleBackend)
        backend.cfg, backend.schema = TestConfig, ""
        stamp = datetime.datetime(2026,10,30,10)
        page = [dict(STARTTIME=stamp, TESTHEADERID=1, MEASUREMENTPARAMETERID=i, VALUEMEAN=i)
                for i in range(2000,1000,-1)]
        last = dict(STARTTIME=stamp, TESTHEADERID=1, MEASUREMENTPARAMETERID=1000, VALUEMEAN=1000)
        with patch.object(backend, "_run", side_effect=[([], [dict(TESTHEADERID=1, STARTTIME=stamp)]), ([],page), ([],[last])]) as run:
            rows = backend._latest_measurement_rows(dict(family="S32", date_from="2026-10-30T09:00:00",date_to="2026-10-30T11:00:00"), "VALUE", None)
        self.assertEqual(len(rows), 1001)
        self.assertEqual(run.call_args.args[1]["measurement_id"], 1001)
        self.assertEqual(run.call_args.args[1]["remaining"], 1000)
        self.assertIn("MEASUREMENTPARAMETERID < :measurement_id", run.call_args.args[0])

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
