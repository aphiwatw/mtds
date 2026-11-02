import csv
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app import create_app
from app.config import Config
from app.explorer import array_samples, three_sigma_band
from app.queries.fixture_backend import FixtureBackend


class ExplorerConfig(Config):
    DATA_BACKEND = "fixture"
    AUTH_ENABLED = False
    PRODUCT_FAMILIES = ("S32",)
    ARRAY_CHART_MAX_POINTS = 5


class ExplorerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.backend = FixtureBackend(ExplorerConfig)
        with patch("app.get_backend", return_value=cls.backend):
            cls.app = create_app(ExplorerConfig)
        cls.client = cls.app.test_client()

    def test_exact_serial_and_step_conditions(self):
        result = self.client.get("/api/data?serial=S32-2GVT91").json
        self.assertEqual(result["total"], 10)
        self.assertEqual(self.client.get("/api/data?serial=S32-2GVT9").json["total"], 0)
        steps = self.client.get("/api/data?table=testheaderstep&testheader_id=136534197&sort_by=SEQ").json["rows"]
        self.assertEqual([s["SEQ"] for s in steps], [1, 2, 3])
        self.assertEqual(str(steps[0]["TEMPERATURE"]), "25")
        self.assertEqual(steps[0]["TESTTYPE"], "Spectral Test")

    def test_numeric_precision_and_actual_string_values(self):
        rows = self.client.get("/api/data?table=measurement&testheaderstep_id=198643209").json["rows"]
        value = next(row["VALUEMEAN"] for row in rows if row["PARAMETERNAME"] == "G Wavelength")
        self.assertEqual(value, 973.6)
        strings = self.client.get("/api/data?table=stringmeasurement&testheaderstep_id=198284606").json["rows"]
        self.assertEqual([r["VALUESTRING"] for r in strings], ["PASS", "PASS"])

    def test_array_metadata_is_lazy_and_chart_is_sampled(self):
        rows = self.client.get("/api/explorer/steps/198643209/arrays").json["rows"]
        self.assertEqual(len(rows), 8)
        self.assertTrue(all("ARRAYVALUE" not in row for row in rows))
        data = self.client.get("/api/explorer/steps/198643209/arrays/153379411").json
        self.assertEqual(data["total_points"], 369)
        self.assertEqual(data["plotted_points"], 5)
        self.assertTrue(data["sampled"])
        self.assertEqual(data["points"][0], {"x": 1, "y": 0.47})
        self.assertEqual(data["points"][-1]["x"], 369)

    def test_csv_keeps_all_values_and_precision(self):
        response = self.client.get("/api/explorer/steps/198643209/arrays/153379411/csv")
        self.assertEqual(response.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 369)
        self.assertEqual(rows[0]["RAWVALUE"], "0.47")
        self.assertEqual(rows[-1]["SAMPLEINDEX"], "369")

    def test_zero_missing_and_nonfinite_array_values(self):
        self.assertEqual(array_samples(0), [{"index": 1, "value": 0.0, "raw": "0"}])
        rows = array_samples("0;;nan;1.234567890123;")
        self.assertEqual(len(rows), 4)
        self.assertIsNone(rows[1]["value"])
        self.assertIsNone(rows[2]["value"])
        self.assertEqual(rows[3]["raw"], "1.234567890123")

    def test_assets_are_scoped_to_the_step(self):
        self.assertEqual(self.client.get("/api/explorer/steps/1/arrays/153379411").status_code, 404)
        self.assertEqual(self.client.get("/api/explorer/steps/1/arrays/153379411/csv").status_code, 404)
        self.assertEqual(self.client.get("/api/explorer/steps/1/attachments/135777577/download").status_code, 404)
        self.assertEqual(self.client.get("/api/explorer/steps/198643209/arrays/1").status_code, 404)

    def test_attachment_download_uses_database_paths(self):
        record = next(r for r in self.backend._data["attachmentdata"] if r["ATTACHMENTID"] == 135777577)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory, "trace.trc")
            source.write_bytes(b"trace fixture")
            # Both archive-first and source fallback use the exact stored path.
            for paths in [dict(ARCHIVEFILENAME=str(source), ATTACHMENTFLENAME=None),
                          dict(ARCHIVEFILENAME=str(source)+".missing", ATTACHMENTFLENAME=str(source))]:
                with patch.dict(record, paths):
                    response = self.client.get("/api/explorer/steps/198643209/attachments/135777577/download")
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.data, b"trace fixture")
                    self.assertIn("attachment;", response.headers["Content-Disposition"])
                    response.close()
            with patch.dict(record, dict(ARCHIVEFILENAME=str(source)+".missing", ATTACHMENTFLENAME="missing.trc")):
                response = self.client.get("/api/explorer/steps/198643209/attachments/135777577/download")
                self.assertEqual(response.status_code, 404)
                self.assertIn("database archive/source paths", response.json["error"])

    def query(self, **extra):
        params = dict(parameter="G Wavelength", family="S32", serial="S32-2GVT91",
                      part="22155421", operation="SpectraTest", step="SpectraTest_DFB",
                      parameter_id="215382", operationstep_id="32384", temperature="25",
                      date_from="2026-09-28T10:40:34", date_to="2026-09-29T10:40:34", limit="500")
        params.update(extra)
        return self.client.get("/api/explorer/run-chart", query_string=params)

    def test_measurement_run_chart_scoped_to_sample(self):
        response = self.query()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["n"], 1)
        self.assertEqual(response.json["points"][0]["value"], 973.6)

    def test_latest_chart_default_limit_and_actual_time_extents(self):
        with patch.object(self.backend, "param_series", return_value={
                "n": 2, "points": [{"t": "2026-10-27T08:30:15", "value": 1},
                                     {"t": "2026-10-29T17:45:30", "value": 2}]}) as run:
            response = self.query(latest="1", date_from="", date_to="", serial="")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["date_from"], "2026-10-27T08:30:15")
            self.assertEqual(response.json["date_to"], "2026-10-29T17:45:30")
            self.assertTrue(run.call_args.args[0]["_latest"])
            self.assertIsNone(run.call_args.args[0]["serial"])
            self.assertEqual(run.call_args.kwargs["limit"], 500)
            self.assertEqual(self.query(latest="1", date_from="", date_to="", limit="147").status_code, 200)
            self.assertEqual(run.call_args.kwargs["limit"], 147)

    def test_run_chart_rejects_unbounded_and_invalid_requests(self):
        for extra in [dict(date_from=""), dict(date_to="2026-10-31T10:40:34"), dict(limit="0"),
                      dict(limit="bad"), dict(family=""), dict(date_from="2027-01-01T00:00:00")]:
            self.assertEqual(self.query(**extra).status_code, 400, extra)
        self.assertEqual(self.client.get("/api/explorer/run-chart").status_code, 400)

    def test_run_chart_timeout_is_user_selectable_and_validated(self):
        with patch.object(self.backend, "param_series", return_value={"points": [], "n": 0}) as run:
            for timeout in (30, 120, ExplorerConfig.EXPLORER_RUN_MAX_TIMEOUT_SECS):
                response = self.query(parameter="TimeoutControlTest", timeout_secs=str(timeout))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(run.call_args.args[0]["_timeout_secs"], timeout)
                self.assertEqual(response.json["timeout_secs"], timeout)
            self.assertEqual(run.call_count, 3)
            for timeout in ("0", "-1", "1.5", "bad", str(ExplorerConfig.EXPLORER_RUN_MAX_TIMEOUT_SECS+1)):
                self.assertEqual(self.query(timeout_secs=timeout).status_code, 400)
            self.assertEqual(run.call_count, 3)

    def test_timeout_is_visible_and_requested_point_count_is_preserved(self):
        with patch.object(self.backend, "param_series", return_value={"timed_out": True, "points": []}) as run:
            response = self.query(limit="999999")
            self.assertEqual(response.status_code, 504)
            self.assertIn("Narrow the period", response.json["error"])
            self.assertEqual(run.call_args.kwargs["limit"], 999999)
            self.assertEqual(run.call_args.args[0]["_timeout_secs"], ExplorerConfig.EXPLORER_RUN_TIMEOUT_SECS)


class SixSigmaTests(unittest.TestCase):
    def test_sample_sigma_and_six_sigma_width_without_specs(self):
        band = three_sigma_band([1, 2, 3, 4, 5])
        self.assertEqual(band["n"], 5)
        self.assertEqual(band["mean"], 3)
        self.assertAlmostEqual(band["sigma"], 2.5 ** 0.5)
        self.assertAlmostEqual(band["lcl"], 3 - 3 * 2.5 ** 0.5)
        self.assertAlmostEqual(band["ucl"] - band["lcl"], band["width_6sigma"])
        self.assertEqual(band["outside_count"], 0)

    def test_outliers_and_exact_boundaries(self):
        self.assertEqual(three_sigma_band([0] * 20 + [100])["outside_count"], 1)
        band = three_sigma_band([-3, 3] + [0] * 17)
        self.assertEqual(band["sigma"], 1)
        self.assertEqual(band["outside_count"], 0)

    def test_empty_single_constant_and_invalid_values(self):
        self.assertIsNone(three_sigma_band([])["mean"])
        self.assertIsNone(three_sigma_band([5])["sigma"])
        self.assertIsNone(three_sigma_band([5])["outside_count"])
        constant = three_sigma_band([7, 7, 7])
        self.assertEqual((constant["lcl"], constant["ucl"], constant["width_6sigma"]), (7, 7, 0))
        filtered = three_sigma_band([1, 3, None, True, float("nan"), float("inf"), "2"])
        self.assertEqual(filtered["n"], 2)
        self.assertEqual(filtered["mean"], 2)

    def test_precision_is_not_rounded_before_limits(self):
        band = three_sigma_band([1e-12, 2e-12, 3e-12])
        self.assertAlmostEqual(band["sigma"] / 1e-12, 1)
        self.assertGreater(band["width_6sigma"], 0)


if __name__ == "__main__":
    unittest.main()
