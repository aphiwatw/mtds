import unittest
from unittest.mock import patch
from app.config import Config
from app.queries.fixture_backend import FixtureBackend
from app.queries.oracle_backend import OracleBackend
from app.queries.genealogy import build_genealogy


class GenealogyTests(unittest.TestCase):
    def test_step_temperatures_and_header_fallback(self):
        headers = [dict(TESTHEADERID=1, SERIALNUMBER="SERIAL", RESULT="DONE"),
                   dict(TESTHEADERID=2, SERIALNUMBER="SERIAL", TEMPERATURE="0", RESULT="PASS")]
        steps = [dict(TESTHEADERSTEPID=2, TESTHEADERID=1, SERIALNUMBER="SERIAL", SEQ=2, OPERATIONSTEPNAME="Test", TEMPERATURE="75", RESULT="DONE"),
                 dict(TESTHEADERSTEPID=1, TESTHEADERID=1, SERIALNUMBER="SERIAL", SEQ=1, OPERATIONSTEPNAME="Test", TEMPERATURE="25", RESULT="PASS"),
                 dict(TESTHEADERSTEPID=3, TESTHEADERID=1, SERIALNUMBER="OTHER", SEQ=3, TEMPERATURE="99")]
        route = build_genealogy("SERIAL", headers, steps)["route"]
        self.assertEqual(route[0]["temperatures"], ["25", "75"])
        self.assertEqual([s["temperature"] for s in route[0]["steps"]], ["25", "75"])
        self.assertEqual(route[1]["temperatures"], ["0"])
        self.assertEqual(route[1]["steps"], [])

    def test_equivalent_temperature_numbers_are_grouped(self):
        route = build_genealogy("SERIAL", [{"TESTHEADERID": 1}], [
            dict(TESTHEADERSTEPID=i, TESTHEADERID=1, SERIALNUMBER="SERIAL", SEQ=i, TEMPERATURE=value)
            for i, value in enumerate(["25", "25.0", "25.00", "0", "-0.0", "RT"], 1)
        ])["route"]
        self.assertEqual(route[0]["temperatures"], ["25", "0", "RT"])
        self.assertEqual(route[0]["steps"][1]["temperature"], "25.0")

    def test_fixture_sample_has_step_temperatures(self):
        backend = FixtureBackend(Config)
        route = backend.genealogy("S32-2GVT91")["route"]
        spectra = next(r for r in route if r["operation"] == "SpectraTest")
        self.assertEqual(spectra["temperatures"], ["25"])
        self.assertEqual(len(spectra["steps"]), 3)
        self.assertEqual(spectra["steps"][0]["step"], "SpectraTest_DFB")

    def test_oracle_fetches_steps_once_with_serial_and_family_binds(self):
        backend = object.__new__(OracleBackend)
        backend.cfg, backend.schema = Config, ""
        with patch.object(backend, "_run", side_effect=[([], []), ([], [])]) as run:
            self.assertEqual(backend.genealogy("SERIAL")["route"], [])
        self.assertEqual(run.call_count, 2)
        sql, binds = run.call_args.args
        self.assertIn("testheaderstep_v", sql)
        self.assertIn("TEMPERATURE", sql)
        self.assertIn("PRODUCTFAMILYNAME IN", sql)
        self.assertEqual(binds["sn"], "SERIAL")


if __name__ == "__main__":
    unittest.main()
