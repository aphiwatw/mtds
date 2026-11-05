import unittest
from unittest.mock import patch
from app.config import Config
from app.queries.fixture_backend import FixtureBackend
from app.queries.oracle_backend import OracleBackend
from app.queries.spec import QuerySpec


class FilterTests(unittest.TestCase):
    def backend(self):
        rows = [dict(TESTHEADERID=i, SERIALNUMBER=str(i), PRODUCTFAMILYNAME=family,
                     OPERATIONNAME="TEST", RESULT=result, STARTTIME="2026-10-29 10:00:00")
                for i, (family, result) in enumerate([
                    ("S29", "DONE"), ("S29", "PASS"), ("S29", "Passed"),
                    ("S29", " done "), ("S29", "Failed"), ("OTHER", "PASS")])]
        with patch("app.queries.fixture_backend._load", side_effect=lambda name: rows if name == "testheader" else []):
            return FixtureBackend(Config)

    def test_fractional_datetimes_normalize_for_oracle_date_columns(self):
        import datetime
        from app.queries.oracle_backend import _norm_dt
        from app.queries.spec import parse_dt, FilterError
        value = "2026-11-02T10:20:30.123456"
        self.assertEqual(parse_dt(value).microsecond, 123456)
        self.assertEqual(_norm_dt(value), "2026-11-02 10:20:30")
        self.assertEqual(_norm_dt(datetime.datetime(2026,11,2,10,20,30,123456)), "2026-11-02 10:20:30")
        self.assertEqual(_norm_dt("2026-11-02"), "2026-11-02 00:00:00")
        self.assertEqual(_norm_dt("2026-11-02T10:20"), "2026-11-02 10:20:00")
        with self.assertRaises(FilterError):
            _norm_dt("invalid datetime")

    def test_direct_measurement_query_respects_optimizer_hint_setting(self):
        class NoHintConfig(Config):
            TREND_USE_FIRST_ROWS_HINT = False
        backend = object.__new__(OracleBackend)
        backend.cfg, backend.schema = NoHintConfig, ""
        with patch.object(backend, "_run", return_value=([], [])) as run:
            result = backend.param_series(dict(family="S32", date_from="2026-11-02T10:20:30.123456"), "VALUE", 5000, limit=25)
        sql, binds = run.call_args.args
        self.assertIn("NO_MERGE(series_rows)", sql)
        self.assertNotIn("FIRST_ROWS", sql)
        self.assertEqual(binds["date_from"], "2026-11-02 10:20:30")
        self.assertEqual(binds["rowcap"], 25)
        self.assertEqual(result["n"], 0)

    def test_fixture_scope_and_exports(self):
        backend = self.backend()
        spec = QuerySpec(table_key="testheader")
        self.assertEqual(backend.query(spec, 100)["total"], 5)
        self.assertEqual(len(backend.query_all(spec, 100)), 5)
        self.assertEqual(backend.query(QuerySpec(table_key="testheader", filters=[]), 100)["total"], 5)
        self.assertEqual(backend.lookups()["families"], list(Config.PRODUCT_FAMILIES))
        self.assertEqual(backend.run_custom("SELECT * FROM testheader_v", {}, 100)["total"], 5)

    def test_yield_status_aliases(self):
        backend = self.backend()
        dashboard = backend.dashboard({})
        self.assertEqual(dashboard["kpis"]["overall_pass_rate"], 80)
        self.assertEqual(dashboard["kpis"]["first_pass_yield"], 80)
        self.assertEqual(dashboard["first_pass_yield_by_op"][0]["final_yield"], 80)
        self.assertEqual(backend.yield_matrix({})["matrix"][0]["cells"][0]["passed"], 4)
        self.assertEqual(backend.pareto({})["items"][0]["failures"], 1)

    def test_oracle_bound_family_scope(self):
        backend = object.__new__(OracleBackend)
        backend.cfg = Config
        for where, binds in [backend._where(QuerySpec(table_key="testheader")), backend._analytics_where({})]:
            self.assertIn("PRODUCTFAMILYNAME IN (", where)
            self.assertEqual([v for k, v in binds.items() if k.startswith("scope_family_")], list(Config.PRODUCT_FAMILIES))
            self.assertNotIn("'S29'", where)

    def test_oracle_status_sql(self):
        backend = object.__new__(OracleBackend)
        backend.cfg = Config
        backend.schema = ""
        statements = []
        def run(sql, binds):
            statements.append(sql)
            return [], []
        backend._run = run
        backend._first_pass_yield({})
        backend.yield_matrix({})
        for sql in statements:
            self.assertIn("IN ('PASSED','PASS','DONE')", sql)
            self.assertIn("PRODUCTFAMILYNAME IN (", sql)


class LookupFreeTests(unittest.TestCase):
    def test_pages_and_legacy_lookups_do_not_call_backend(self):
        from app import create_app
        from unittest.mock import Mock
        class PageConfig(Config):
            AUTH_ENABLED = False
            PRODUCT_FAMILIES = ("S29", "H13")
        backend = Mock()
        with patch("app.get_backend", return_value=backend):
            client = create_app(PageConfig).test_client()
        for url in ["/", "/yield"]:
            response = client.get(url)
            self.assertEqual(response.status_code, 200)
            html = response.get_data(as_text=True)
            self.assertIn('["S29", "H13"]', html)
            self.assertNotIn("MTDS.lookups", html)
            self.assertNotIn("cascadingFilters", html)
        for url in ["/api/lookups", "/api/lookups/dependent?family=S29&include_parameters=1"]:
            response = client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["families"], ["S29", "H13"])
            for key in ["parts", "operations", "steps", "stations", "operators", "parameters"]:
                self.assertEqual(response.json[key], [])
        self.assertEqual(client.get("/trend").status_code, 404)
        self.assertEqual(client.get("/api/trend/series").status_code, 404)
        self.assertNotIn("Parameter Trend", client.get("/").get_data(as_text=True))
        self.assertEqual(client.get("/genealogy").status_code, 200)
        self.assertEqual(backend.mock_calls, [])


if __name__ == "__main__":
    unittest.main()
