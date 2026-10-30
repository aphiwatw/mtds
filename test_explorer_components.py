import unittest
from unittest.mock import patch
from app import create_app
from app.config import Config
from app.queries.fixture_backend import FixtureBackend
from app.queries.oracle_backend import OracleBackend


class ComponentConfig(Config):
    DATA_BACKEND = "fixture"
    AUTH_ENABLED = False
    PRODUCT_FAMILIES = ("S32",)
    MAX_ROW_CAP = 2


class ComponentTests(unittest.TestCase):
    def setUp(self):
        self.backend = FixtureBackend(ComponentConfig)
        with patch("app.get_backend", return_value=self.backend):
            self.client = create_app(ComponentConfig).test_client()

    def test_module_maps_to_chip_and_click_loads_raw_test_fields(self):
        data = self.client.get("/api/explorer/components?serial=S32-2GVT91").json
        self.assertEqual(data["rows"][0]["SERIAL_NUMBER"], "VMJU32")
        self.assertNotIn("ITH", data["rows"][0])
        data = self.client.get("/api/explorer/components?serial=S32-2GVT91&chip=VMJU32").json
        self.assertEqual(data["rows"][0]["ITH"], 74.595)
        self.assertEqual(data["rows"][0]["SIGMA"], 0)
        self.assertIn("DEVICE_FILE_NAME", data["columns"])

    def test_exact_module_and_chip_must_both_match(self):
        other = dict(self.backend._diodes[0], LOT_NO="OTHER", ITH=999)
        self.backend._diodes.append(other)
        for query in ["serial=S32-2GVT9", "serial=2GVT91", "serial=S32-2GVT91&chip=WRONG"]:
            self.assertEqual(self.client.get("/api/explorer/components?"+query).json["rows"], [])
        rows = self.client.get("/api/explorer/components?serial=S32-2GVT91&chip=VMJU32").json["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ITH"], 74.595)

    def test_required_filters_and_row_cap(self):
        for query in ["", "?serial=", "?serial=S32-2GVT91&chip="]:
            self.assertEqual(self.client.get("/api/explorer/components"+query).status_code, 400)
        base = self.backend._diodes[0]
        self.backend._diodes.extend(dict(base, SERIAL_NUMBER="CHIP"+str(i)) for i in range(3))
        data = self.client.get("/api/explorer/components?serial=S32-2GVT91").json
        self.assertTrue(data["capped"])
        self.assertEqual(len(data["rows"]), ComponentConfig.MAX_ROW_CAP)

    def test_operation_misc_is_attached_by_header_and_deduplicated(self):
        self.backend._data["testheadermisc"].append(dict(self.backend._data["testheadermisc"][0]))
        rows = self.client.get("/api/explorer/runs/136534197/misc").json["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["MISCDESC"], "LDTemp")
        rows = self.client.get("/api/explorer/runs/136534234/misc").json["rows"]
        self.assertEqual({row["MISCDESC"] for row in rows}, {"CaseTemperature", "InternalTemperature"})
        self.assertTrue(all(row["TESTHEADERID"] == 136534234 for row in rows))
        self.assertEqual(self.client.get("/api/explorer/runs/999999/misc").json["rows"], [])

    def test_misc_respects_configured_family_scope(self):
        class OtherConfig(ComponentConfig):
            PRODUCT_FAMILIES = ("OTHER",)
        backend = FixtureBackend(OtherConfig)
        self.assertEqual(backend.header_misc(136534197, 10), [])

    def test_oracle_uses_bound_module_chip_and_scoped_header_queries(self):
        backend = object.__new__(OracleBackend)
        backend.cfg, backend.schema = ComponentConfig, "TDS"
        with patch.object(backend, "_run", return_value=([], [])) as run:
            backend.module_components("MODULE'", 3, chip="CHIP'")
            sql, binds = run.call_args.args
            self.assertIn("TDSMES.d_staging_diode_data", sql)
            self.assertIn("LOT_NO = :module_serial", sql)
            self.assertIn("SERIAL_NUMBER = :chip_serial", sql)
            self.assertNotIn("MODULE'", sql)
            self.assertEqual(binds["chip_serial"], "CHIP'")
            self.assertEqual(run.call_args.kwargs["timeout_secs"], ComponentConfig.EXPLORER_RUN_TIMEOUT_SECS)
            backend.header_misc(136534197, 3)
            sql, binds = run.call_args.args
            self.assertIn("SELECT DISTINCT", sql)
            self.assertIn("TDS.testheadermisc_v", sql)
            self.assertIn("TESTHEADERID = :b1", sql)
            self.assertEqual(binds["b1"], 136534197)
            self.assertEqual(binds["scope_family_0"], "S32")

    def test_page_has_top_genealogy_and_optional_sources_are_lazy(self):
        with patch.object(self.backend, "module_components") as components, patch.object(self.backend, "header_misc") as misc:
            response = self.client.get("/explorer")
            self.assertEqual(response.status_code, 200)
            html = response.data.decode()
            self.assertLess(html.index('id="componentGenealogy"'), html.index('id="runs"'))
            components.assert_not_called()
            misc.assert_not_called()


if __name__ == "__main__":
    unittest.main()
