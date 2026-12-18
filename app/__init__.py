"""Lumentum LITEVIEW - manufacturing test visibility and analysis.

A read-only Flask web app for browsing, analyzing, and visualizing the 3-level
manufacturing test-data hierarchy (testheader -> testheaderstep ->
{measurement, string, image} parameters).

Pages are server-rendered Jinja2; data grids and charts fetch JSON from the
``/api/*`` endpoints. No endpoint can emit a write statement: list queries are
built from validated :class:`QuerySpec` objects, and the Custom Query endpoint
runs everything through the SELECT-only validator.
"""
from __future__ import annotations

import functools

from flask import (Flask, Response, abort, jsonify, render_template, request,
                   session)

from .config import Config
from .columns import TABLES, OPERATION_ROUTE
from .exporting import to_csv, to_xlsx
from .queries import (CANONICAL_QUERIES, Filter, FilterError, QuerySpec,
                      get_backend)
from .security import SqlValidationError, validate_select
from .queries.spec import cycle_time_minutes


def create_app(config_object: type = Config) -> Flask:
    app = Flask(__name__)
    app.config.from_object(config_object)
    cfg = config_object

    # Surface backend query timing/errors (e.g. mtds.oracle) in the console.
    import logging
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("mtds").setLevel(logging.INFO)

    backend = get_backend(cfg)

    # ------------------------------------------------------------------ auth
    def require_auth(view):
        @functools.wraps(view)
        def wrapper(*a, **kw):
            if not cfg.AUTH_ENABLED:
                return view(*a, **kw)
            token = (request.headers.get("X-Auth-Token")
                     or request.args.get("token")
                     or session.get("token"))
            if token and token == cfg.AUTH_TOKEN:
                session["token"] = token
                return view(*a, **kw)
            abort(401)
        return wrapper

    from .explorer import register_explorer_routes
    register_explorer_routes(app, backend, cfg, require_auth)
    from .binning import register_binning_routes
    register_binning_routes(app, backend, cfg, require_auth)
    from .custom_query import register_custom_query_routes
    register_custom_query_routes(app, backend, cfg, require_auth)

    # -------------------------------------------------------------- helpers
    def build_spec_from_request() -> QuerySpec:
        """Build a validated QuerySpec from query-string parameters."""
        table_key = request.args.get("table", "testheader")
        if table_key not in TABLES:
            raise FilterError(f"Unknown table '{table_key}'.")

        filters: list[Filter] = []
        # Generic single-column filters: filter_col / filter_op / filter_val,
        # repeatable via filter_col=...&filter_col=... pairing by index.
        cols = request.args.getlist("filter_col")
        ops = request.args.getlist("filter_op")
        vals = request.args.getlist("filter_val")
        for i, col in enumerate(cols):
            op = ops[i] if i < len(ops) else "eq"
            val = vals[i] if i < len(vals) else ""
            if val == "":
                continue
            filters.append(Filter(column=col, op=op, value=val))

        # Convenience named filters mapped to canonical columns.
        named = {
            "serial": ("SERIALNUMBER", "eq"),
            "serial_like": ("SERIALNUMBER", "like"),
            "family": ("PRODUCTFAMILYNAME", "eq"),
            "part": ("PARTNUMBER", "eq"),
            "operation": ("OPERATIONNAME", "eq"),
            "station": ("TESTSTATION", "eq"),
            "operator": ("OPERATORID", "eq"),
            "result": ("RESULT", "eq"),
            "testheader_id": ("TESTHEADERID", "eq"),
            "testheaderstep_id": ("TESTHEADERSTEPID", "eq"),
            "parameter": ("PARAMETERNAME", "eq"),
        }
        for q, (col, op) in named.items():
            v = request.args.get(q)
            if v:
                if col in TABLES[table_key]["columns"]:
                    filters.append(Filter(column=col, op=op, value=v))

        date_col = request.args.get("date_column")
        if not date_col and "STARTTIME" in TABLES[table_key]["columns"]:
            date_col = "STARTTIME"

        spec = QuerySpec(
            table_key=table_key,
            filters=filters,
            date_column=date_col,
            date_from=request.args.get("date_from") or None,
            date_to=request.args.get("date_to") or None,
            sort_by=request.args.get("sort_by") or None,
            sort_dir=request.args.get("sort_dir", "asc"),
            page=int(request.args.get("page", 1)),
            page_size=int(request.args.get("page_size", cfg.DEFAULT_PAGE_SIZE)),
            columns=(request.args.getlist("columns") or None),
        )
        spec.validate(cfg.MAX_PAGE_SIZE)
        return spec

    def analytics_filters() -> dict:
        return {
            "family": request.args.get("family") or None,
            "part": request.args.get("part") or None,
            "operation": request.args.get("operation") or None,
            "step": request.args.get("step") or None,
            "station": request.args.get("station") or None,
            "operator": request.args.get("operator") or None,
            "date_from": request.args.get("date_from") or None,
            "date_to": request.args.get("date_to") or None,
        }

    # ----------------------------------------------------------- error JSON
    @app.errorhandler(FilterError)
    @app.errorhandler(SqlValidationError)
    def _bad_request(e):
        return jsonify({"error": str(e)}), 400

    @app.errorhandler(401)
    def _unauth(e):
        return jsonify({"error": "Authentication required."}), 401

    # =====================================================================
    # REQUEST LOGGING — client IP for every request
    # =====================================================================
    # X-Forwarded-For: when the app is behind a reverse proxy/LB (nginx, IIS,
    # F5) the proxy puts the original client IP in this header. Without it,
    # request.remote_addr would be the proxy's address. The first value in the
    # comma-separated list is the original client.
    @app.before_request
    def _log_client_ip():
        import logging
        fwd = request.headers.get("X-Forwarded-For", "")
        ip = fwd.split(",")[0].strip() if fwd else (request.remote_addr or "-")
        logging.getLogger("mtds.access").info(
            "%s %s from %s", request.method, request.path, ip)

    # =====================================================================
    # PAGE ROUTES (server-rendered shells; data fetched via /api)
    # =====================================================================
    @app.route("/")
    @require_auth
    def page_dashboard():
        return render_template("dashboard.html", page="dashboard",
                               route=OPERATION_ROUTE)

    @app.route("/explorer")
    @require_auth
    def page_explorer():
        return render_template("explorer.html", page="explorer")

    @app.route("/yield")
    @require_auth
    def page_yield():
        return render_template("yield.html", page="yield")

    @app.route("/binning")
    @require_auth
    def page_binning():
        return render_template("binning.html", page="binning")

    @app.route("/binning/parameters")
    @require_auth
    def page_binning_parameters():
        return render_template("binning_parameters.html", page="binning-parameters")

    @app.route("/query")
    @require_auth
    def page_query():
        from .queries import query_templates
        schema = {key: {"view": f"{cfg.ORACLE_SCHEMA}.{meta['view']}" if cfg.ORACLE_SCHEMA and cfg.DATA_BACKEND == "oracle" else meta["view"], "columns": meta["columns"],
                        "numeric": sorted(meta["numeric"]), "datetime": sorted(meta["datetime"])}
                  for key, meta in TABLES.items()}
        return render_template("query.html", page="query", canonical=query_templates(cfg), schema=schema)

    @app.route("/genealogy")
    @require_auth
    def page_genealogy():
        return render_template("genealogy.html", page="genealogy")

    # =====================================================================
    # JSON API
    # =====================================================================
    @app.route("/api/health")
    def api_health():
        return jsonify(backend.healthcheck())

    @app.route("/api/lookups")
    @app.route("/api/lookups/dependent")
    @require_auth
    def api_lookups():
        # Compatibility endpoints: configuration only, never query the DB.
        return jsonify(families=list(cfg.PRODUCT_FAMILIES), parts=[],
                       operations=[], steps=[], stations=[], operators=[],
                       parameters=[], route=OPERATION_ROUTE)

    @app.route("/api/meta/columns")
    @require_auth
    def api_meta_columns():
        out = {}
        for tk, meta in TABLES.items():
            out[tk] = {
                "view": meta["view"], "pk": meta["pk"],
                "columns": meta["columns"],
                "numeric": sorted(meta["numeric"]),
                "datetime": sorted(meta["datetime"]),
                "opaque": sorted(meta["opaque"]),
            }
        return jsonify(out)

    @app.route("/api/data")
    @require_auth
    def api_data():
        spec = build_spec_from_request()
        result = backend.query(spec, cfg.MAX_ROW_CAP)
        return jsonify(result)

    @app.route("/api/export")
    @require_auth
    def api_export():
        spec = build_spec_from_request()
        fmt = request.args.get("format", "csv").lower()
        rows = backend.query_all(spec, cfg.MAX_ROW_CAP)
        cols = spec.columns or TABLES[spec.table_key]["columns"]
        fname = f"{TABLES[spec.table_key]['view']}_export"
        if fmt == "xlsx":
            data = to_xlsx(rows, cols, sheet_name=spec.table_key)
            return Response(
                data,
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="{fname}.xlsx"'})
        data = to_csv(rows, cols)
        return Response(data, mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{fname}.csv"'})

    # ---- Image serving --------------------------------------------------
    # Browsers block navigation to file:// URLs from an http(s) page, so a
    # raw UNC/file path in an <a href> silently does nothing when clicked.
    # Instead the front-end points the lightbox/new-tab at this endpoint,
    # which streams the bytes from the configured share root (if reachable).
    # When the share isn't mounted we return a structured 404 so the UI can
    # fall back to showing the path + a copy button.
    import os as _os
    import mimetypes as _mimetypes

    def _resolve_image_path(raw: str) -> str | None:
        """Map a stored UNC/local path to a path on this host.

        Honors cfg.IMAGE_SHARE_ROOT: if set, the leading share prefix is
        replaced by the local mount root. Returns an absolute filesystem
        path or None when nothing usable can be derived.
        """
        if not raw:
            return None
        p = str(raw).strip().strip('"')
        if not p:
            return None
        root = (getattr(cfg, "IMAGE_SHARE_ROOT", "") or "").strip()
        if root:
            # Normalize both sides to forward slashes for prefix logic, then
            # join the trailing filename/subpath onto the local root.
            norm = p.replace("\\", "/")
            base = _os.path.basename(norm)
            candidate = _os.path.join(root, base)
            if _os.path.isfile(candidate):
                return candidate
            # Also try preserving the last two path segments (…/dir/file).
            parts = [s for s in norm.split("/") if s]
            if len(parts) >= 2:
                candidate2 = _os.path.join(root, parts[-2], parts[-1])
                if _os.path.isfile(candidate2):
                    return candidate2
            return candidate  # may not exist; caller checks
        # No share root configured: only a path already on this host works.
        local = p.replace("\\", "/")
        return local if _os.path.isabs(local) else None

    @app.route("/api/image")
    @require_auth
    def api_image():
        raw = request.args.get("path", "")
        resolved = _resolve_image_path(raw)
        if not resolved or not _os.path.isfile(resolved):
            return jsonify({
                "error": "Image not available on the server.",
                "detail": ("No IMAGE_SHARE_ROOT is configured, or the file is "
                           "not reachable from the app host."),
                "path": raw,
            }), 404
        ctype = _mimetypes.guess_type(resolved)[0] or "application/octet-stream"
        with open(resolved, "rb") as fh:
            data = fh.read()
        disp = "inline" if request.args.get("download") not in ("1", "true") else "attachment"
        fname = _os.path.basename(resolved)
        return Response(data, mimetype=ctype,
                        headers={"Content-Disposition": f'{disp}; filename="{fname}"'})

    # ---- Dashboard / Yield analytics ----
    @app.route("/api/dashboard")
    @require_auth
    def api_dashboard():
        return jsonify(backend.dashboard(analytics_filters()))

    @app.route("/api/dashboard/latest")
    @require_auth
    def api_dashboard_latest():
        f = analytics_filters()
        spec = QuerySpec(
            table_key="testheader",
            filters=[Filter(column="PRODUCTFAMILYNAME", op="eq", value=f["family"])] if f["family"] else [],
            date_column="STARTTIME", date_from=f["date_from"], date_to=f["date_to"],
            sort_by="STARTTIME", sort_dir="desc",
            columns=["SERIALNUMBER", "PARTNUMBER", "OPERATIONNAME", "STARTTIME", "ENDTIME", "RESULT"],
        )
        spec.validate(cfg.MAX_PAGE_SIZE)
        limit = min(500, cfg.MAX_ROW_CAP)
        rows = backend.latest_serials(spec, limit)
        for row in rows:
            row["CYCLETIME"] = cycle_time_minutes(row.get("STARTTIME"), row.pop("ENDTIME", None), precision=6)
        return jsonify(rows=rows,
                       columns=["SERIALNUMBER", "PARTNUMBER", "OPERATIONNAME", "STARTTIME", "CYCLETIME", "RESULT"],
                       numeric=["CYCLETIME"], datetime=["STARTTIME"],
                       cycle_time_units="minutes", limit=limit)

    @app.get("/api/yield/raw.csv")
    @require_auth
    def api_yield_raw():
        f = analytics_filters()
        if not f["date_from"] or not f["date_to"]:
            raise FilterError("Choose FROM and TO datetimes for the raw-data export.")
        from .queries.spec import parse_dt
        start, end = parse_dt(f["date_from"]), parse_dt(f["date_to"])
        if not start or not end or start > end:
            raise FilterError("Choose a valid datetime period.")
        raw_filters = [Filter("PRODUCTFAMILYNAME", "eq", f["family"])] if f["family"] else []
        if f["part"] not in (None, "", "all"):
            raw_filters.append(Filter("PARTNUMBER", "eq", f["part"]))
        spec = QuerySpec(table_key="testheader", date_column="STARTTIME", date_from=f["date_from"], date_to=f["date_to"],
                         filters=raw_filters, sort_by="STARTTIME", sort_dir="desc")
        spec.validate(cfg.MAX_PAGE_SIZE)
        # Prepare the complete file before sending it: database errors cannot
        # otherwise be reported reliably once a streaming response has started.
        import tempfile
        from flask import send_file
        from .exporting import csv_chunks
        output = tempfile.TemporaryFile(mode="w+b")
        rows = backend.iter_export_rows(spec)
        try:
            for chunk in csv_chunks(rows, TABLES["testheader"]["columns"]):
                output.write(chunk)
            size = output.tell()
            output.seek(0)
            response = send_file(output, mimetype="text/csv", as_attachment=True,
                                 download_name="liteview_yield_test_runs.csv", conditional=False, max_age=0)
            response.content_length = size
            response.headers["X-Result-Capped"] = "false"
            response.headers["Cache-Control"] = "no-store"
            response.call_on_close(output.close)
            return response
        except BaseException:
            output.close()
            raise
        finally:
            rows.close()

    @app.route("/api/yield/matrix")
    @require_auth
    def api_yield_matrix():
        group = request.args.get("group", "day")
        return jsonify(backend.yield_matrix(analytics_filters(), group=group))

    @app.route("/api/yield/pareto")
    @require_auth
    def api_yield_pareto():
        by = request.args.get("by", "operation")
        return jsonify(backend.pareto(analytics_filters(), by=by))

    @app.route("/api/yield/parameter")
    @require_auth
    def api_param_yield():
        param = request.args.get("parameter")
        if not param:
            raise FilterError("parameter is required.")
        return jsonify(backend.param_yield(analytics_filters(), param))

    # ---- Genealogy / traceability ----
    @app.route("/api/genealogy")
    @require_auth
    def api_genealogy():
        serial = request.args.get("serial")
        if not serial:
            raise FilterError("serial is required.")
        return jsonify(backend.genealogy(serial))

    @app.route("/api/genealogy/report")
    @require_auth
    def api_genealogy_report():
        serial = request.args.get("serial")
        if not serial:
            raise FilterError("serial is required.")
        fmt = request.args.get("format", "xlsx").lower()
        report = backend.full_report(serial, cfg.MAX_ROW_CAP)
        if fmt == "json":
            return jsonify(report)
        # Multi-sheet xlsx: one sheet per level.
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        import io
        wb = Workbook()
        wb.remove(wb.active)
        for tk in TABLES:
            rows = report.get(tk, [])
            cols = TABLES[tk]["columns"]
            ws = wb.create_sheet(title=tk[:31])
            ws.append(cols)
            for cell in ws[1]:
                cell.fill = PatternFill("solid", fgColor="1B3A6B")
                cell.font = Font(bold=True, color="FFFFFF")
            for r in rows:
                ws.append([_xv(r.get(c)) for c in cols])
            ws.freeze_panes = "A2"
        out = io.BytesIO()
        wb.save(out)
        return Response(
            out.getvalue(),
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="report_{serial}.xlsx"'})

    return app


def _xv(v):
    import datetime
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.isoformat()
    return v


# Module-level app for `flask run` / gunicorn.
app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
