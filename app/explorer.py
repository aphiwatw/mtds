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
    from .run_chart_cache import RunChartCache
    run_cache = RunChartCache(getattr(cfg, "RUN_CHART_CACHE_SECS", 30))
    @app.get("/api/explorer/components")
    @require_auth
    def explorer_components():
        from .columns import DIODE_COLUMNS, DIODE_LINK_COLUMNS
        serial = request.args.get("serial", "").strip()
        if not serial:
            raise FilterError("A module serial number is required.")
        chip = request.args.get("chip")
        if chip is not None:
            chip = chip.strip()
            if not chip:
                raise FilterError("A chip serial number is required.")
        rows = backend.module_components(serial, cfg.MAX_ROW_CAP + 1, chip=chip)
        return jsonify(serial=serial, chip=chip, rows=rows[:cfg.MAX_ROW_CAP], capped=len(rows) > cfg.MAX_ROW_CAP,
                       row_cap=cfg.MAX_ROW_CAP, columns=DIODE_COLUMNS if chip is not None else DIODE_LINK_COLUMNS)

    @app.get("/api/explorer/runs/<int:header_id>/misc")
    @require_auth
    def explorer_header_misc(header_id):
        rows = backend.header_misc(header_id, cfg.MAX_ROW_CAP + 1)
        return jsonify(rows=rows[:cfg.MAX_ROW_CAP], columns=TABLES["testheadermisc"]["columns"],
                       capped=len(rows) > cfg.MAX_ROW_CAP, row_cap=cfg.MAX_ROW_CAP)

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

    def plot_arrays(step_id, array_id):
        y_row = record_for("arraydata", step_id, array_id)
        if y_row is None:
            return None
        x_id = request.args.get("x_array_id")
        x_row = None
        if x_id:
            try:
                x_id = int(x_id)
            except ValueError:
                raise FilterError("X array ID must be an integer.")
            x_row = record_for("arraydata", step_id, x_id)
            if x_row is None:
                return None
        y_samples = array_samples(y_row.get("ARRAYVALUE"))
        x_samples = array_samples(x_row.get("ARRAYVALUE")) if x_row else None
        count = max(len(y_samples), len(x_samples)) if x_samples is not None else len(y_samples)
        pairs = []
        for index in range(count):
            y = y_samples[index] if index < len(y_samples) else None
            x = x_samples[index] if x_samples is not None and index < len(x_samples) else None
            pairs.append({"index": index + 1, "x": x["value"] if x else (index + 1 if x_samples is None else None),
                          "y": y["value"] if y else None,
                          "x_raw": x["raw"] if x else (str(index + 1) if x_samples is None else ""),
                          "y_raw": y["raw"] if y else ""})
        return y_row, x_row, pairs, len(y_samples), len(x_samples) if x_samples is not None else None

    @app.get("/api/explorer/steps/<int:step_id>/arrays/<int:array_id>")
    @require_auth
    def explorer_array(step_id, array_id):
        data = plot_arrays(step_id, array_id)
        if data is None:
            return jsonify(error="Array not found for this step."), 404
        row, x_row, pairs, y_count, x_count = data
        total = len(pairs)
        cap = max(2, cfg.ARRAY_CHART_MAX_POINTS)
        numeric_pairs = sum(pair["x"] is not None and pair["y"] is not None for pair in pairs)
        shown = [pairs[round(i * (total - 1) / (cap - 1))] for i in range(cap)] if total > cap else pairs
        points = [{"x": pair["x"], "y": pair["y"]} for pair in shown]
        for record in (row, x_row):
            if record:
                record.pop("ARRAYVALUE", None)
        return jsonify(array=row, x_array=x_row, points=points, total_points=total,
                       plotted_points=len(points), sampled=total > cap, paired_points=numeric_pairs,
                       x_count=x_count, y_count=y_count, length_mismatch=x_count is not None and x_count != y_count)

    @app.get("/api/explorer/steps/<int:step_id>/arrays/<int:array_id>/csv")
    @require_auth
    def explorer_array_csv(step_id, array_id):
        data = plot_arrays(step_id, array_id)
        if data is None:
            return jsonify(error="Array not found for this step."), 404
        row, x_row, pairs, _, _ = data
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        if x_row is None:
            writer.writerow(["ARRAYDATAID", "ARRAYPARAMETERID", "PARAMETERNAME", "UNITS", "ARRAYPOSITION", "SAMPLEINDEX", "RAWVALUE"])
            for pair in pairs:
                writer.writerow([row.get(c) for c in ("ARRAYDATAID", "ARRAYPARAMETERID", "PARAMETERNAME", "UNITS", "ARRAYPOSITION")] + [pair["index"], pair["y_raw"]])
        else:
            writer.writerow(["SAMPLEINDEX", "X_ARRAYDATAID", "X_PARAMETERNAME", "X_UNITS", "X_RAWVALUE", "Y_ARRAYDATAID", "Y_PARAMETERNAME", "Y_UNITS", "Y_RAWVALUE"])
            for pair in pairs:
                writer.writerow([pair["index"], x_row["ARRAYDATAID"], x_row["PARAMETERNAME"], x_row.get("UNITS"), pair["x_raw"], row["ARRAYDATAID"], row["PARAMETERNAME"], row.get("UNITS"), pair["y_raw"]])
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
        fetch_all = request.args.get("all") == "1" or (not latest and not request.args.get("limit"))
        limit = None
        if not fetch_all:
            try:
                limit = int(request.args.get("limit", "500"))
            except ValueError:
                raise FilterError("Point count must be an integer.")
            if limit < 1:
                raise FilterError("Point count must be positive.")
        maximum_timeout = cfg.EXPLORER_RUN_MAX_TIMEOUT_SECS
        try:
            timeout = int(request.args.get("timeout_secs", str(cfg.EXPLORER_RUN_TIMEOUT_SECS)))
        except ValueError:
            raise FilterError("Timeout must be a whole number of seconds.")
        if not 1 <= timeout <= maximum_timeout:
            raise FilterError(f"Choose a timeout between 1 and {maximum_timeout} seconds.")
        filters.update(_timeout_secs=timeout, _explorer=True)
        if latest:
            end = datetime.now().replace(microsecond=0)
            start = end - timedelta(days=cfg.EXPLORER_RUN_MAX_DAYS)
            filters.update(_latest=True, date_from=start.isoformat(), date_to=end.isoformat())
        else:
            filters.update(date_from=start.isoformat(), date_to=end.isoformat())
        scope_keys = ("family", "part", "operation", "step", "serial", "parameter_id", "operationstep_id", "temperature")
        cache_key = (parameter, latest, limit, timeout, tuple(filters.get(key) for key in scope_keys),
                     None if latest else filters.get("date_from"), None if latest else filters.get("date_to"))
        produce = lambda: backend.param_series(filters, parameter, cfg.MAX_ROW_CAP, limit=limit, fetch_all=fetch_all)
        if fetch_all or limit > 10000:
            result, age = produce(), None
        else:
            result, age = run_cache.get(cache_key, produce)
        result["timeout_secs"] = timeout
        result["cache_hit"] = age is not None
        result["cache_age_seconds"] = age
        if result.get("timed_out"):
            result["error"] = f"Run-chart query timed out after {timeout} seconds. Narrow the period, select This serial only, or increase Timeout and click Plot again."
            return jsonify(result), 504
        band = three_sigma_band(point.get("value") for point in result.get("points", []) if point.get("t"))
        result["six_sigma"] = band
        for point in result.get("points", []):
            value = point.get("value")
            valid = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and bool(point.get("t"))
            point["outside_3sigma"] = (value < band["lcl"] or value > band["ucl"]) if valid and band["sigma"] is not None else None
            point["sigma_z"] = (value - band["mean"]) / band["sigma"] if valid and band["sigma"] is not None and band["sigma"] > 0 else None
        result["range_mode"] = "latest" if latest else "period"
        result["all_points"] = fetch_all
        if latest:
            result["search_days"] = cfg.EXPLORER_RUN_MAX_DAYS
            result["requested_limit"] = limit
        if result.get("points"):
            result["date_from"] = result["points"][0]["t"]
            result["date_to"] = result["points"][-1]["t"]
        return jsonify(result)
