"""Refresh pinned browser assets on an internet-connected development machine.

Deployment uses the checked-in files and does not run this script.
"""
import base64
import hashlib
import io
import json
from pathlib import Path
import tarfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "app" / "static" / "vendor"
PACKAGES = [
    ("chart.js", "4.4.1", "package/dist/chart.umd.js", "chart.umd.js"),
    ("chartjs-adapter-date-fns", "3.0.0", "package/dist/chartjs-adapter-date-fns.bundle.min.js", "chartjs-adapter-date-fns.bundle.min.js"),
    ("hammerjs", "2.0.8", "package/hammer.min.js", "hammer.min.js"),
    ("chartjs-plugin-zoom", "2.0.1", "package/dist/chartjs-plugin-zoom.min.js", "chartjs-plugin-zoom.min.js"),
    # License snapshots for code embedded in the UMD/date-adapter bundles.
    ("date-fns", "2.29.3", None, None),
    ("@kurkle/color", "0.3.2", None, None),
]


def download(url):
    with urlopen(url, timeout=45) as response:
        return response.read()


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    records = []
    for package, version, member, filename in PACKAGES:
        metadata = json.loads(download(f"https://registry.npmjs.org/{package}/{version}"))
        archive = download(metadata["dist"]["tarball"])
        integrity = metadata["dist"]["integrity"]
        algorithm, digest = integrity.split("-", 1)
        actual = base64.b64encode(hashlib.new(algorithm, archive).digest()).decode()
        if actual != digest:
            raise ValueError(f"Integrity check failed: {package}@{version}")
        files = []
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            if member:
                content = tar.extractfile(member).read()
                if not content or b"<html" in content[:100].lower():
                    raise ValueError(f"Invalid JavaScript file: {package}")
                (DEST / filename).write_bytes(content)
                files.append({"file": filename, "sha256": hashlib.sha256(content).hexdigest()})
            licenses = [name for name in tar.getnames() if name.lower() in
                        ("package/license", "package/license.md", "package/license.txt")]
            if not licenses:
                raise ValueError(f"No license found: {package}")
            license_file = package.replace("@", "").replace("/", "-") + "-LICENSE.txt"
            content = tar.extractfile(licenses[0]).read()
            (DEST / license_file).write_bytes(content)
            files.append({"file": license_file, "sha256": hashlib.sha256(content).hexdigest()})
        records.append({"package": package, "version": version,
                        "role": "browser asset" if member else "embedded dependency license snapshot",
                        "source": metadata["dist"]["tarball"], "integrity": integrity, "files": files})
        print(f"Bundled {package}@{version}", flush=True)
    (DEST / "manifest.json").write_text(json.dumps(records, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
