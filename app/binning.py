"""Read-only binning yield dashboard routes."""
from __future__ import annotations

import re
import tempfile
from datetime import datetime

from flask import jsonify, request, send_file

from .queries.spec import FilterError

RECORD_COLUMNS = [
    "PRODUCT_LINE", "VERSION", "LOT_NO", "SERIAL_NO", "JDE_PRODUCT_ID", "GENERIC_PRODUCT_ID",
    "BINH_BIN_DATETIME", "BINH_STATUS", "BIN_RULE", "BATCHSEQ", "BIN_SEQ_NO",
]
PARAMETER_RECORD_COLUMNS = [
    "PRODUCT_LINE", "PRODUCT_LINE_VERSION", "GN_GROUP", "SERIAL_NO", "JDE_PRODUCT_ID",
    "PSM_VERSION", "PARAMETER_NAME", "PARAMETER_VALUE", "UNITS", "PARAMETER_DATE",
    "TESTHEADER_ID", "PARAMETER_RESULT", "BINNING_DATE", "BIN_SEQ_NO", "LSL", "USL",
    "OUT_OF_SPEC",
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
    for value in request.args.getlist("serials"):
        for serial in re.split(r"[,;\s]+", value.strip()):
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


def binning_parameter_filters(cfg):
    filters = binning_filters(cfg)
    start = datetime.strptime(filters["date_from"], "%Y-%m-%d").date()
    end = datetime.strptime(filters["date_to"], "%Y-%m-%d").date()
    if (end - start).days > 30:
        raise FilterError("Choose a date range of 31 days or less for parameter analysis.")
    filters["generic_product_id"] = (request.args.get("generic_product_id") or "").strip()
    filters["jde_product_id"] = (request.args.get("jde_product_id") or "").strip().upper()
    filters["psm_version"] = (request.args.get("psm_version") or "ALL").strip().upper()
    if filters["psm_version"] != "ALL":
        try:
            filters["psm_version"] = int(filters["psm_version"])
        except ValueError:
            raise FilterError("PSM version must be a number or All versions.")
    return filters


def register_binning_routes(app, backend, cfg, require_auth):
    @app.get("/api/binning/parameters")
    @require_auth
    def api_binning_parameters():
        filters = binning_parameter_filters(cfg)
        return jsonify(backend.binning_parameter_summary(filters))

    @app.get("/api/binning/parameters/series")
    @require_auth
    def api_binning_parameter_series():
        filters = binning_parameter_filters(cfg)
        parameters = [value.strip() for value in request.args.get("parameters", "").split(",") if value.strip()]
        if not parameters:
            parameter = (request.args.get("parameter") or "").strip()
            parameters = [parameter] if parameter else []
        if not parameters:
            raise FilterError("Choose a parameter to open its run chart.")
        if len(parameters) > 4 or len(set(parameters)) != len(parameters):
            raise FilterError("Choose up to four unique parameters for a run chart.")
        if not filters["jde_product_id"]:
            raise FilterError("Choose a JDE product to open its run chart.")
        if filters["psm_version"] == "ALL":
            raise FilterError("Choose a PSM version to open its run chart.")
        return jsonify(backend.binning_parameter_series(filters, parameters))

    @app.get("/api/binning/parameters/export.csv")
    @require_auth
    def api_binning_parameter_export():
        filters = binning_parameter_filters(cfg)
        from .exporting import csv_chunks
        output = tempfile.TemporaryFile(mode="w+b")
        rows = backend.iter_binning_parameter_records(filters)
        try:
            for chunk in csv_chunks(rows, PARAMETER_RECORD_COLUMNS):
                output.write(chunk)
            size = output.tell()
            output.seek(0)
            response = send_file(output, mimetype="text/csv", as_attachment=True,
                                 download_name="liteview_binning_parameter_readings.csv",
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

    @app.get("/api/binning/dashboard")
    @require_auth
    def api_binning_dashboard():
        filters = binning_filters(cfg)
        return jsonify(backend.binning_dashboard(filters))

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
