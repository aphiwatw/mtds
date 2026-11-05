import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
from app import create_app
from app.config import Config


class PageAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.resources = []
        self.scripts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("src"):
            self.scripts.append(attrs["src"])
            self.resources.append(attrs["src"])
        if tag == "link" and attrs.get("href"):
            self.resources.append(attrs["href"])
        if tag == "img" and attrs.get("src"):
            self.resources.append(attrs["src"])


class OfflineAssetsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class OfflineConfig(Config):
            AUTH_ENABLED = False
        cls.backend = Mock()
        with patch("app.get_backend", return_value=cls.backend):
            cls.client = create_app(OfflineConfig).test_client()

    def test_all_pages_reference_local_assets_and_load_dependencies_in_order(self):
        expected = ["chart.umd.js", "chartjs-adapter-date-fns.bundle.min.js", "hammer.min.js", "chartjs-plugin-zoom.min.js"]
        for path in ["/", "/explorer", "/yield", "/query", "/genealogy"]:
            with self.subTest(page=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                assets = PageAssets()
                assets.feed(response.get_data(as_text=True))
                for url in assets.resources:
                    self.assertFalse(urlsplit(url).scheme or urlsplit(url).netloc, url)
                    resource = self.client.get(url)
                    self.assertEqual(resource.status_code, 200, url)
                    resource.close()
                vendor = [Path(url).name for url in assets.scripts if "/vendor/" in url]
                self.assertEqual(vendor, expected)
        self.assertEqual(self.backend.mock_calls, [])

    def test_vendor_assets_match_integrity_manifest_and_include_licenses(self):
        root = Path("app/static/vendor")
        manifest = json.loads((root/"manifest.json").read_text(encoding="utf-8"))
        for package in manifest:
            self.assertTrue(any(item["file"].endswith("LICENSE.txt") for item in package["files"]))
            for item in package["files"]:
                data = (root/item["file"]).read_bytes()
                self.assertTrue(data)
                self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])

    def test_styles_and_app_scripts_do_not_require_public_font_or_chart_hosts(self):
        css = Path("app/static/css/app.css").read_text(encoding="utf-8")
        self.assertNotIn("@import", css)
        self.assertNotIn("https://", css)
        self.assertIn("'Segoe UI'", css)
        for path in Path("app/static/js").glob("*.js"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("cdn.jsdelivr.net", text)
            self.assertNotIn("fonts.googleapis.com", text)


if __name__ == "__main__":
    unittest.main()
