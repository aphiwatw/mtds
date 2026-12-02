"""Read-only binning yield dashboard routes."""
from __future__ import annotations

import re
import tempfile
from datetime import datetime

from flask import jsonify, request, send_file

from .queries.spec import FilterError

RECORD_COLUMNS = [
    "PRODUCT_LINE", "VERSION", "LOT_NO", "SERIAL_NO", "JDE_PRODUCT_ID",
    "BINH_BIN_DATETIME", "BINH_STATUS", "BIN_RULE", "BATCHSEQ", "BIN_SEQ_NO",
]


def binning_filters(cfg):
    family = (request.args.get("family") or "").strip().upper()
    if not family:
        raise FilterError("Choose a product line before querying binning data.")
    if family not in cfg.PRODUCT_FAMILIES:
        raise FilterError("Choose a configured product line.")
    date_from = (request.args.get("date_from") or "").strip()
    date_to = (request.args.get("date_to") or "").strip()
    try:
        start = datetime.strptime(date_from, "%Y-%m-%d").date()
        end = datetime.strptime(date_to, "%Y-%m-%d").date()
    except ValueError:
        raise FilterError("Choose a valid start and end date.")
    if start > end:
        raise FilterError("Start date must be on or before end date.")
    if (end - start).days > 365:
        raise FilterError("Choose a date range of 366 days or less.")

    serials = []
    for serial in re.split(r"[,;\s]+", request.args.get("serials", "").strip()):
        serial = serial.strip().upper()
        if serial and serial not in serials:
            serials.append(serial)
    if len(serials) > 50:
        raise FilterError("Search up to 50 serial numbers at a time.")

    status = (request.args.get("status") or "ALL").strip().upper()
    if status not in {"ALL", "PASS", "FAIL"}:
        raise FilterError("Result filter must be All, Pass, or Fail.")
    return {"family": family, "date_from": start.isoformat(), "date_to": end.isoformat(),
            "serials": serials, "status": status}


def register_binning_routes(app, backend, cfg, require_auth):
    @app.get("/api/binning/dashboard")
    @require_auth
    def api_binning_dashboard():
        filters = binning_filters(cfg)
        return jsonify(backend.binning_dashboard(filters, cfg.MAX_ROW_CAP))

    @app.get("/api/binning/export.csv")
    @require_auth
    def api_binning_export():
        filters = binning_filters(cfg)
        from .exporting import csv_chunks
        output = tempfile.TemporaryFile(mode="w+b")
        rows = backend.iter_binning_records(filters)
        try:
            for chunk in csv_chunks(rows, RECORD_COLUMNS):
                output.write(chunk)
            size = output.tell()
            output.seek(0)
            response = send_file(output, mimetype="text/csv", as_attachment=True,
                                 download_name="liteview_binning_results.csv",
                                 conditional=False, max_age=0)
            response.content_length = size
            response.headers["Cache-Control"] = "no-store"
            response.call_on_close(output.close)
            return response
        except BaseException:
            output.close()
            raise
        finally:
            close = getattr(rows, "close", None)
            if close:
                close()
