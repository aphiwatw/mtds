"""Step-scoped Explorer array and attachment APIs (read-only)."""
from __future__ import annotations

import csv
import io
import math
import ntpath
import os
import statistics
from datetime import datetime, timedelta
from flask import jsonify, request, Response, send_file
from .columns import TABLES
from .queries.spec import QuerySpec, Filter, FilterError, parse_dt


def three_sigma_band(values):
    """Exploratory mean +/- 3 sample-SD limits (total width 6 sigma).

    Limits are estimated from the selected observations, not specification
    limits or a frozen production-control baseline. No rounding before flags.
    """
    values = [float(value) for value in values
              if isinstance(value, (int, float)) and not isinstance(value, bool)
              and math.isfinite(value)]
    n = len(values)
    mean = statistics.fmean(values) if n else None
    sigma = statistics.stdev(values) if n >= 2 else None
    lower = mean - 3 * sigma if sigma is not None else None
    upper = mean + 3 * sigma if sigma is not None else None
    return {"method": "sample_standard_deviation", "n": n, "mean": mean,
            "sigma": sigma, "lcl": lower, "ucl": upper,
            "width_6sigma": 6 * sigma if sigma is not None else None,
            "outside_count": sum(value < lower or value > upper for value in values) if sigma is not None else None}


def array_samples(raw):
    """Preserve sample positions, zero values and original numeric precision."""
    if raw is None:
        return []
    text = str(raw)
    tokens = text.split(";") if ";" in text else (text.split(",") if "," in text else text.split())
    if tokens and not tokens[-1].strip():
        tokens.pop()
    samples = []
    for index, token in enumerate(tokens, 1):
        try:
            value = float(token.strip())
            if not math.isfinite(value):
                value = None
        except (ValueError, TypeError):
            value = None
        samples.append({"index": index, "value": value, "raw": token})
    return samples


def register_explorer_routes(app, backend, cfg, require_auth):
    def spec_for(table, step_id, record_id=None, columns=None):
        filters = [Filter("TESTHEADERSTEPID", "eq", step_id)]
        if record_id is not None:
            filters.append(Filter(TABLES[table]["pk"], "eq", record_id))
        spec = QuerySpec(table_key=table, filters=filters, columns=columns,
                         sort_by=TABLES[table]["pk"], sort_dir="asc")
        spec.validate(cfg.MAX_PAGE_SIZE)
        return spec

    def record_for(table, step_id, record_id):
        rows = backend.query_all(spec_for(table, step_id, record_id), 1)
        return rows[0] if rows else None

    @app.get("/api/explorer/steps/<int:step_id>/arrays")
    @require_auth
    def explorer_arrays(step_id):
        columns = [c for c in TABLES["arraydata"]["columns"] if c != "ARRAYVALUE"]
        rows = backend.query_all(spec_for("arraydata", step_id, columns=columns), cfg.MAX_ROW_CAP)
        return jsonify(rows=rows, capped=len(rows) >= cfg.MAX_ROW_CAP)

    @app.get("/api/explorer/steps/<int:step_id>/arrays/<int:array_id>")
    @require_auth
    def explorer_array(step_id, array_id):
        row = record_for("arraydata", step_id, array_id)
        if row is None:
            return jsonify(error="Array not found for this step."), 404
        samples = array_samples(row.pop("ARRAYVALUE", None))
        total = len(samples)
        cap = max(2, cfg.ARRAY_CHART_MAX_POINTS)
        if total > cap:
            samples = [samples[round(i * (total - 1) / (cap - 1))] for i in range(cap)]
        return jsonify(array=row, points=[{"x": p["index"], "y": p["value"]} for p in samples],
                       total_points=total, plotted_points=len(samples), sampled=total > cap)

    @app.get("/api/explorer/steps/<int:step_id>/arrays/<int:array_id>/csv")
    @require_auth
    def explorer_array_csv(step_id, array_id):
        row = record_for("arraydata", step_id, array_id)
        if row is None:
            return jsonify(error="Array not found for this step."), 404
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["ARRAYDATAID", "ARRAYPARAMETERID", "PARAMETERNAME", "UNITS", "ARRAYPOSITION", "SAMPLEINDEX", "RAWVALUE"])
        for sample in array_samples(row.get("ARRAYVALUE")):
            writer.writerow([row.get(c) for c in ("ARRAYDATAID", "ARRAYPARAMETERID", "PARAMETERNAME", "UNITS", "ARRAYPOSITION")] + [sample["index"], sample["raw"]])
        return Response(output.getvalue().encode("utf-8-sig"), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="array_{array_id}.csv"'})

    @app.get("/api/explorer/steps/<int:step_id>/attachments")
    @require_auth
    def explorer_attachments(step_id):
        rows = backend.query_all(spec_for("attachmentdata", step_id), cfg.MAX_ROW_CAP)
        return jsonify(rows=rows, capped=len(rows) >= cfg.MAX_ROW_CAP)

    @app.get("/api/explorer/steps/<int:step_id>/attachments/<int:attachment_id>/download")
    @require_auth
    def explorer_attachment_download(step_id, attachment_id):
        row = record_for("attachmentdata", step_id, attachment_id)
        if row is None:
            return jsonify(error="Attachment not found for this step."), 404
        # Use only the archive/source paths stored on this database record.
        for raw in [row.get("ARCHIVEFILENAME"), row.get("ATTACHMENTFLENAME")]:
            if not raw:
                continue
            path = str(raw).strip()
            if os.path.isabs(path) and os.path.isfile(path):
                return send_file(path, as_attachment=True, download_name=ntpath.basename(path), conditional=True)
        return jsonify(error="Attachment file is not reachable at its database archive/source paths. Check that the server account can read the stored network share."), 404

    @app.get("/api/explorer/run-chart")
    @require_auth
    def explorer_run_chart():
        parameter = request.args.get("parameter", "").strip()
        if not parameter:
            raise FilterError("A measurement parameter is required.")
        latest = request.args.get("latest") == "1"
        start = end = None
        if not latest:
            start, end = parse_dt(request.args.get("date_from")), parse_dt(request.args.get("date_to"))
            if not start or not end or start > end:
                raise FilterError("Choose valid FROM and TO datetimes, with FROM before TO.")
            if end - start > timedelta(days=cfg.EXPLORER_RUN_MAX_DAYS):
                raise FilterError(f"Choose a period of at most {cfg.EXPLORER_RUN_MAX_DAYS} days; use narrower periods for faster charts.")
        filters = {key: request.args.get(key) or None for key in
                   ("family", "part", "operation", "step", "serial", "parameter_id", "operationstep_id", "temperature")}
        if not filters["family"] or (not filters["serial"] and not (filters["part"] and filters["operation"] and filters["step"])):
            raise FilterError("Run charts require a product family and either a serial number or product, operation and step.")
        try:
            limit = int(request.args.get("limit", "500"))
        except ValueError:
            raise FilterError("Point limit must be an integer.")
        if limit < 1:
            raise FilterError("Point limit must be positive.")
        limit = min(limit, cfg.MAX_ROW_CAP, cfg.TREND_MAX_POINTS_ALL)
        filters.update(_timeout_secs=cfg.EXPLORER_RUN_TIMEOUT_SECS, _explorer=True)
        if latest:
            end = datetime.now().replace(microsecond=0)
            start = end - timedelta(days=cfg.EXPLORER_RUN_MAX_DAYS)
            filters.update(_latest=True, date_from=start.isoformat(), date_to=end.isoformat())
        else:
            filters.update(date_from=start.isoformat(), date_to=end.isoformat())
        result = backend.param_series(filters, parameter, cfg.MAX_ROW_CAP, limit=limit)
        if result.get("timed_out"):
            result["error"] = "Run-chart query timed out. Narrow the period, lower the point limit, or select This serial only."
            return jsonify(result), 504
        band = three_sigma_band(point.get("value") for point in result.get("points", []) if point.get("t"))
        result["six_sigma"] = band
        for point in result.get("points", []):
            value = point.get("value")
            valid = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and bool(point.get("t"))
            point["outside_3sigma"] = (value < band["lcl"] or value > band["ucl"]) if valid and band["sigma"] is not None else None
            point["sigma_z"] = (value - band["mean"]) / band["sigma"] if valid and band["sigma"] is not None and band["sigma"] > 0 else None
        result["range_mode"] = "latest" if latest else "period"
        if latest:
            result["search_days"] = cfg.EXPLORER_RUN_MAX_DAYS
            result["requested_limit"] = limit
        if result.get("points"):
            result["date_from"] = result["points"][0]["t"]
            result["date_to"] = result["points"][-1]["t"]
        return jsonify(result)
