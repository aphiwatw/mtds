"""Validated, bounded Custom Query endpoints."""
import math
import re
import time
from datetime import date, datetime
from flask import request, jsonify
from .security import validate_select, named_bind_names, SqlValidationError, QueryExecutionError
from .queries.spec import FilterError
from .queries import query_templates


def query_payload():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise FilterError("Request body must be a JSON object.")
    sql = body.get("sql", "")
    if not isinstance(sql, str):
        raise FilterError("sql must be a string.")
    validated = validate_select(sql)
    supplied = body.get("binds", {})
    if not isinstance(supplied, dict):
        raise FilterError("binds must be a JSON object.")
    normalized = {}
    for key, value in supplied.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise FilterError("Bind names must be identifiers without a leading colon.")
        name = key.lower()
        if name in normalized:
            raise FilterError(f"Duplicate bind name '{key}'.")
        if isinstance(value, bool) or not (value is None or isinstance(value, (str, int, float))):
            raise FilterError(f"Bind '{key}' must be a string, number or null.")
        if isinstance(value, float) and not math.isfinite(value):
            raise FilterError(f"Bind '{key}' must contain a finite number.")
        normalized[name] = value
    names = named_bind_names(validated.sql)
    missing = [name for name in names if name not in normalized]
    unused = [name for name in normalized if name not in names]
    return body, validated, {name: normalized[name] for name in names if name in normalized}, names, missing, unused


def integer_option(body, key, default, maximum):
    value = body.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not re.fullmatch(r"[0-9]+", str(value).strip()):
        raise FilterError(f"{key} must be a whole number between 1 and {maximum}.")
    value = int(value)
    if value < 1 or value > maximum:
        raise FilterError(f"{key} must be between 1 and {maximum}.")
    return value


def register_custom_query_routes(app, backend, cfg, require_auth):
    @app.post("/api/query/validate")
    @require_auth
    def api_query_validate():
        try:
            _, validated, _, names, missing, unused = query_payload()
            return jsonify(valid=True, normalized=validated.sql, bind_names=names,
                           missing_binds=missing, unused_binds=unused)
        except (SqlValidationError, FilterError) as error:
            return jsonify(valid=False, error=str(error)), 400

    @app.post("/api/query/run")
    @require_auth
    def api_query_run():
        try:
            body, validated, binds, _, missing, unused = query_payload()
            if missing:
                raise FilterError("Missing bind values: " + ", ".join(":" + name for name in missing))
            limit = integer_option(body, "limit", cfg.MAX_ROW_CAP, cfg.MAX_ROW_CAP)
            timeout = integer_option(body, "timeout_secs", min(15, cfg.CUSTOM_QUERY_TIMEOUT_SECS), cfg.CUSTOM_QUERY_TIMEOUT_SECS)
            start = time.perf_counter()
            result = backend.run_custom(validated.sql, binds, limit, timeout_secs=timeout)
            result["rows"] = [{column: value.isoformat() if isinstance(value, (date, datetime)) else value
                               for column, value in row.items()} for row in result["rows"]]
            result.update(elapsed_ms=round((time.perf_counter() - start) * 1000), timeout_secs=timeout, unused_binds=unused)
            return jsonify(result)
        except (SqlValidationError, FilterError) as error:
            return jsonify(error=str(error)), 400
        except QueryExecutionError as error:
            app.logger.warning("Custom query execution failed: %s", error)
            return jsonify(error=str(error)), error.status_code

    @app.get("/api/query/canonical")
    @require_auth
    def api_query_canonical():
        return jsonify(query_templates(cfg))
