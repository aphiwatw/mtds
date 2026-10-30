import datetime
import unittest
from unittest.mock import patch, Mock
from app import create_app
from app.config import Config
from app.queries import query_templates
from app.queries.fixture_backend import FixtureBackend
from app.queries.oracle_backend import OracleBackend
from app.security import validate_select, named_bind_names, SqlValidationError, QueryExecutionError


class QueryConfig(Config):
    DATA_BACKEND = "fixture"
    AUTH_ENABLED = False
    MAX_ROW_CAP = 50
    CUSTOM_QUERY_TIMEOUT_SECS = 10
    PRODUCT_FAMILIES = ("S32",)


class CustomQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.backend = FixtureBackend(QueryConfig)
        with patch("app.get_backend", return_value=cls.backend):
            cls.client = create_app(QueryConfig).test_client()

    def payload(self, **changes):
        body = dict(sql="SELECT TESTHEADERID, SERIALNUMBER FROM testheader_v WHERE SERIALNUMBER = :sn ORDER BY TESTHEADERID DESC", binds={"sn": "S32-2GVT91"}, limit=5, timeout_secs=5)
        body.update(changes)
        return body

    def test_current_templates_and_reference_render_without_execution(self):
        response = self.client.get("/query")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Bind parameters (JSON)", response.text)
        self.assertIn("View and column reference", response.text)
        for key, template in query_templates(QueryConfig).items():
            self.assertIn("\nFROM", template["sql"])
            result = self.client.post("/api/query/run", json=self.payload(sql=template["sql"], binds=template["binds"]))
            self.assertEqual(result.status_code, 200, (key, result.json))
            self.assertLessEqual(len(result.json["rows"]), 5)
        self.assertNotIn("ARRAYVALUE", query_templates(QueryConfig)["arraydata"]["sql"])

    def test_bound_run_limit_sort_and_metadata(self):
        response = self.client.post("/api/query/run", json=self.payload())
        self.assertEqual(response.status_code, 200)
        data = response.json
        self.assertEqual(len(data["rows"]), 5)
        self.assertTrue(data["capped"])
        ids = [r["TESTHEADERID"] for r in data["rows"]]
        self.assertEqual(ids, sorted(ids, reverse=True))
        self.assertEqual(data["timeout_secs"], 5)
        self.assertGreaterEqual(data["elapsed_ms"], 0)

    def test_case_insensitive_binds_unused_values_and_missing_parameters(self):
        sql = "SELECT SERIALNUMBER FROM testheader_v WHERE SERIALNUMBER = :SN"
        response = self.client.post("/api/query/run", json=self.payload(sql=sql, binds={"sn": "S32-2GVT91", "unused": 123}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["unused_binds"], ["unused"])
        self.assertEqual(len(response.json["rows"]), 5)
        validation = self.client.post("/api/query/validate", json=self.payload(binds={}))
        self.assertTrue(validation.json["valid"])
        self.assertEqual(validation.json["missing_binds"], ["sn"])
        self.assertEqual(self.client.post("/api/query/run", json=self.payload(binds={})).status_code, 400)

    def test_invalid_payloads_are_rejected_before_execution(self):
        bad = [[], self.payload(sql=3), self.payload(binds=[]), self.payload(binds={"sn": []}),
               self.payload(binds={"sn": True}), self.payload(binds={"sn": "x", "SN": "y"}),
               self.payload(binds={":sn": "x"}), self.payload(limit=0), self.payload(limit=51),
               self.payload(limit=True), self.payload(limit=1.5), self.payload(timeout_secs=11),
               self.payload(sql="DELETE FROM testheader_v"), self.payload(sql="SELECT * FROM testheader_v; SELECT 1 FROM dual")]
        with patch.object(self.backend, "run_custom") as execute:
            for body in bad:
                response = self.client.post("/api/query/run", json=body)
                self.assertEqual(response.status_code, 400, body)
            execute.assert_not_called()

    def test_fixture_does_not_silently_ignore_unsupported_sql(self):
        for sql in ["SELECT COUNT(*) FROM testheader_v", "SELECT SERIALNUMBER FROM testheader_v WHERE SERIALNUMBER = :sn AND PRODUCTFAMILYNAME = 'S32'", "SELECT UNKNOWN FROM testheader_v"]:
            self.assertEqual(self.client.post("/api/query/run", json=self.payload(sql=sql)).status_code, 400)
        response = self.client.post("/api/query/run", json=self.payload(binds={"sn": None}))
        self.assertEqual(response.json["rows"], [])

    def test_quoted_literals_do_not_become_binds_or_statement_separators(self):
        sql = "SELECT ';:ignored' AS VALUE, :Actual FROM dual -- :comment"
        self.assertEqual(named_bind_names(validate_select(sql).sql), ["actual"])
        with self.assertRaises(SqlValidationError):
            named_bind_names("SELECT :1 FROM dual")

    def test_execution_errors_remain_json_and_preserve_timeout_status(self):
        with patch.object(self.backend, "run_custom", side_effect=QueryExecutionError("Narrow the query", 504)):
            response = self.client.post("/api/query/run", json=self.payload())
            self.assertEqual(response.status_code, 504)
            self.assertEqual(response.json["error"], "Narrow the query")

    def test_oracle_internal_cap_does_not_override_user_binds(self):
        backend = object.__new__(OracleBackend)
        backend.cfg = QueryConfig
        with patch.object(backend, "_run", return_value=(["X"], [{"X": i} for i in range(4)])) as run:
            result = backend.run_custom("SELECT :liteview_result_cap AS X FROM dual", {"liteview_result_cap": 99}, 3, timeout_secs=5)
        self.assertEqual(len(result["rows"]), 3)
        self.assertTrue(result["capped"])
        self.assertEqual(run.call_args.args[1]["liteview_result_cap"], 99)
        self.assertEqual(run.call_args.args[1]["liteview_result_cap_"], 4)
        self.assertEqual(run.call_args.kwargs["timeout_secs"], 5)
        with patch.object(backend, "_run", return_value=(["X"], [{"X": 1}]*3)):
            self.assertFalse(backend.run_custom("SELECT X FROM example", {}, 3)["capped"])
        with patch.object(backend, "_run", return_value=(["X", "X"], [])):
            with self.assertRaises(QueryExecutionError):
                backend.run_custom("SELECT X, X FROM example", {}, 3)
        with patch.object(backend, "_run", side_effect=RuntimeError("DPY-4024: timeout")):
            with self.assertRaises(QueryExecutionError) as error:
                backend.run_custom("SELECT X FROM example", {}, 3)
            self.assertEqual(error.exception.status_code, 504)


if __name__ == "__main__":
    unittest.main()
