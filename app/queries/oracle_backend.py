"""Oracle data backend (python-oracledb).

Only loaded when ``MTDS_DATA_BACKEND=oracle``. Queries use parameterized ``SELECT`` statements. Interactive grids are capped;
run charts page measurements and raw CSV exports fetch in batches without a
fixed total row cap. Column and table names come exclusively from the
validated canonical lists in :mod:`app.columns`; user input only ever appears
as bind values. Custom queries pass through :func:`app.security.validate_select`
first and are then wrapped in a capped outer SELECT.

This module never emits a write statement.
"""
from __future__ import annotations

from ..columns import TABLES, OPERATION_ROUTE
from ..security import validate_select
from .spec import QuerySpec, FilterError
# Reuse the exact spec-verdict and capability math from the fixture backend so
# parameter yield and Cp/Cpk are identical regardless of backend.
from .fixture_backend import _within_spec, _capability

try:
    import oracledb  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    oracledb = None


_OP_SQL = {
    "eq": "=", "ne": "!=", "gte": ">=", "lte": "<=", "gt": ">", "lt": "<",
}

# -----------------------------------------------------------------------------
# Reference catalog tables. These are tiny, fast-to-scan dimension tables
# containing the *catalog* of valid families/parts/operations/steps/parameters.
# Sourcing the dropdowns from these (rather than `SELECT DISTINCT` against the
# huge measurementparameter_v / testheader_v fact tables) makes the catalog
# queries effectively instant. View names can be overridden via cfg/.env.
#
# Linkage (what each table can narrow):
#   PRODUCTDATA_V    family <-> part
#   OPERATIONSTEP_V  operation <-> step
#   PARAMETER_V      operation/step -> parameter   (no link to family/part)
#
# Stations and operators are NOT in any reference table; they remain sourced
# from testheader_v with the lookback bound (already fast).
# -----------------------------------------------------------------------------
REF_VIEW_PRODUCT_DEFAULT = "PRODUCTDATA_V"
REF_VIEW_OPSTEP_DEFAULT = "OPERATIONSTEP_V"
REF_VIEW_PARAMETER_DEFAULT = "PARAMETER_V"

# Oracle format mask matching how we normalize date binds below.
_ORA_DT_FMT = "YYYY-MM-DD HH24:MI:SS"


def _norm_dt(v):
    """Normalize a date/datetime filter value to 'YYYY-MM-DD HH24:MI:SS'.

    HTML <input type="date"> sends 'YYYY-MM-DD'; <input type="datetime-local">
    sends 'YYYY-MM-DDTHH:MM'. We bind a clean string and let Oracle parse it
    with an explicit TO_DATE mask, avoiding ORA-01861 (reliance on the session's
    implicit NLS date format).
    """
    from .spec import parse_dt
    if v is None or not str(v).strip():
        return None
    parsed = parse_dt(v)
    if parsed is None:
        raise FilterError("Choose a valid date or datetime.")
    # Oracle DATE columns have second precision; remove fractional seconds
    # before binding with the matching TO_DATE format mask.
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def _date_expr(bind_name: str) -> str:
    """SQL expression that parses a bound date string with an explicit mask."""
    return f"TO_DATE(:{bind_name}, '{_ORA_DT_FMT}')"


def _coerce_part(v):
    """PARTNUMBER is numeric in the views; bind an int when possible so Oracle
    doesn't implicitly convert (and the filter actually matches)."""
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return v


def _qualified(view: str, schema: str) -> str:
    return f"{schema}.{view}" if schema else view


class MeasurementWindowTimeout(TimeoutError):
    def __init__(self, rows):
        super().__init__("DPY-4024: run-chart query budget reached")
        self.rows = list(rows)


class OracleBackend:
    name = "oracle"

    def __init__(self, cfg):
        if oracledb is None:
            raise RuntimeError(
                "python-oracledb is not installed. `pip install oracledb` "
                "or run with MTDS_DATA_BACKEND=fixture."
            )
        self.cfg = cfg
        self.schema = cfg.ORACLE_SCHEMA
        dsn = cfg.effective_dsn()
        if not (cfg.ORACLE_USER and dsn):
            raise RuntimeError("Oracle connection is not fully configured.")
        # Thick mode (only when explicitly enabled) — needs Instant Client.
        if cfg.ORACLE_THICK:
            init_kwargs = {}
            if cfg.ORACLE_LIB_DIR:
                init_kwargs["lib_dir"] = cfg.ORACLE_LIB_DIR
            oracledb.init_oracle_client(**init_kwargs)
        # A pooled, read-only connection. The DB account itself must be
        # granted SELECT-only; the app adds defense-in-depth on top.
        self.pool = oracledb.create_pool(
            user=cfg.ORACLE_USER,
            password=cfg.ORACLE_PASSWORD,
            dsn=dsn,
            min=cfg.ORACLE_POOL_MIN,
            max=cfg.ORACLE_POOL_MAX,
            increment=cfg.ORACLE_POOL_INCREMENT,
        )
        # Reference view names — overridable via cfg/.env so a different
        # schema layout doesn't require code changes.
        self.ref_view_product = getattr(cfg, "REF_VIEW_PRODUCT", None) or REF_VIEW_PRODUCT_DEFAULT
        self.ref_view_opstep = getattr(cfg, "REF_VIEW_OPSTEP", None) or REF_VIEW_OPSTEP_DEFAULT
        self.ref_view_parameter = getattr(cfg, "REF_VIEW_PARAMETER", None) or REF_VIEW_PARAMETER_DEFAULT

        # Warm the pool so the FIRST real request doesn't pay connection setup +
        # library-cache warmup (a big part of why the first query looked far
        # slower than later ones). Best-effort; failure here is non-fatal.
        if bool(getattr(cfg, "ORACLE_WARMUP_ON_START", True)):
            try:
                import logging, time as _time
                t0 = _time.time()
                self._run("SELECT 1 FROM DUAL", {})
                logging.getLogger("mtds.oracle").info(
                    "pool warmup OK in %.2fs", _time.time() - t0)
            except Exception as e:  # pragma: no cover
                import logging
                logging.getLogger("mtds.oracle").warning("pool warmup skipped: %s", e)

    # -- helpers -----------------------------------------------------------
    def _connect(self, timeout_secs=None):
        conn = self.pool.acquire()
        # Abort any single statement that runs longer than the configured
        # timeout (ms), so a runaway query fails fast with a clear error rather
        # than hanging the browser indefinitely. 0 disables the timeout. A
        # per-call override (e.g. a longer budget for the trend plot) wins.
        secs = timeout_secs if timeout_secs is not None else int(getattr(self.cfg, "QUERY_TIMEOUT_SECS", 30) or 0)
        timeout_ms = int(secs or 0) * 1000
        if timeout_ms > 0:
            try:
                conn.call_timeout = timeout_ms
            except Exception:
                pass
        # Best-effort: make the session read-only. Skipped by default since it
        # adds a network round-trip per request and the DB account is already
        # read-only; enable via MTDS_ORACLE_SET_READ_ONLY=1 if you need it.
        if getattr(self.cfg, "ORACLE_SET_READ_ONLY", False):
            try:
                with conn.cursor() as cur:
                    cur.execute("SET TRANSACTION READ ONLY")
            except Exception:
                pass
        return conn

    def _run(self, sql, binds, timeout_secs=None):
        import logging
        logging.getLogger("mtds.oracle").debug("SQL: %s | binds: %s", sql, binds)
        with self._connect(timeout_secs=timeout_secs) as conn:
            with conn.cursor() as cur:
                # Tune batch fetching to cut network round-trips. The thin-mode
                # default arraysize (100) means ~N/100 round-trips to pull N
                # rows; raising it is the single biggest win for "slow in the
                # app but fast in SQL Developer" (which only fetches a screenful).
                try:
                    cur.arraysize = int(getattr(self.cfg, "ORACLE_ARRAYSIZE", 1000) or 1000)
                    cur.prefetchrows = int(getattr(self.cfg, "ORACLE_PREFETCHROWS", 1000) or 1000)
                except Exception:
                    pass
                cur.execute(sql, binds)
                cols = [d[0] for d in cur.description]
                rows = [dict(zip(cols, self._clean_row(r))) for r in cur.fetchall()]
                return cols, rows

    @staticmethod
    def _clean_row(row):
        """Materialize Oracle LOB values to plain strings so results are
        JSON-serializable (e.g. imagedata_v.CLOB_DATA comes back as a LOB)."""
        out = []
        for v in row:
            # oracledb LOB objects expose .read(); detect duck-typed.
            if v is not None and hasattr(v, "read") and not isinstance(v, (str, bytes)):
                try:
                    v = v.read()
                except Exception:
                    v = str(v)
            if isinstance(v, bytes):
                try:
                    v = v.decode("utf-8", "replace")
                except Exception:
                    v = None
            out.append(v)
        return out

    # -- lifecycle ---------------------------------------------------------
    def healthcheck(self) -> dict:
        try:
            cols, rows = self._run("SELECT 1 AS OK FROM DUAL", {})
            return {"backend": "oracle", "ok": True}
        except Exception as e:  # pragma: no cover
            return {"backend": "oracle", "ok": False, "error": str(e)}

    def _family_scope(self):
        from ..config import Config
        families = getattr(self.cfg, "PRODUCT_FAMILIES", Config.PRODUCT_FAMILIES)
        binds = {f"scope_family_{i}": value for i, value in enumerate(families)}
        if not binds:
            return ["1 = 0"], {}
        return ["PRODUCTFAMILYNAME IN (" + ", ".join(":" + key for key in binds) + ")"], binds

    # -- WHERE builder -----------------------------------------------------
    def _where(self, spec: QuerySpec):
        clauses, binds = self._family_scope()
        i = 0
        for flt in spec.filters:
            i += 1
            b = f"b{i}"
            col = flt.column  # already validated against canonical list
            if flt.op == "like":
                clauses.append(f"UPPER({col}) LIKE UPPER(:{b})")
                binds[b] = f"%{flt.value}%"
            elif flt.op == "in":
                vals = flt.value if isinstance(flt.value, (list, tuple)) else [flt.value]
                names = []
                for j, v in enumerate(vals):
                    bn = f"{b}_{j}"
                    names.append(f":{bn}")
                    binds[bn] = v
                clauses.append(f"{col} IN ({', '.join(names)})")
            else:
                clauses.append(f"{col} {_OP_SQL[flt.op]} :{b}")
                binds[b] = flt.value
        if spec.date_column and (spec.date_from or spec.date_to):
            if spec.date_from:
                i += 1
                b = f"b{i}"
                clauses.append(f"{spec.date_column} >= {_date_expr(b)}")
                binds[b] = _norm_dt(spec.date_from)
            if spec.date_to:
                i += 1
                b = f"b{i}"
                clauses.append(f"{spec.date_column} <= {_date_expr(b)}")
                binds[b] = _norm_dt(spec.date_to)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return where, binds

    def query(self, spec: QuerySpec, row_cap: int) -> dict:
        meta = TABLES[spec.table_key]
        view = _qualified(meta["view"], self.schema)
        cols = spec.columns or meta["columns"]
        sel = ", ".join(cols)
        where, binds = self._where(spec)
        order = ""
        if spec.sort_by:
            order = f" ORDER BY {spec.sort_by} {'DESC' if spec.sort_dir == 'desc' else 'ASC'}"
        else:
            order = f" ORDER BY {meta['pk']}"
        offset = (spec.page - 1) * spec.page_size
        # Count (capped) for pagination UX.
        cnt_sql = f"SELECT COUNT(*) AS C FROM (SELECT 1 FROM {view}{where} FETCH FIRST :cap ROWS ONLY)"
        cnt_binds = dict(binds)
        cnt_binds["cap"] = row_cap
        _, cnt_rows = self._run(cnt_sql, cnt_binds)
        total = cnt_rows[0]["C"] if cnt_rows else 0

        sql = (f"SELECT {sel} FROM {view}{where}{order} "
               f"OFFSET :off ROWS FETCH FIRST :ps ROWS ONLY")
        page_binds = dict(binds)
        page_binds["off"] = offset
        page_binds["ps"] = spec.page_size
        _, rows = self._run(sql, page_binds)
        return {
            "rows": rows, "columns": cols, "total": total,
            "page": spec.page, "page_size": spec.page_size,
            "row_cap": row_cap, "capped": total >= row_cap,
        }

    def query_all(self, spec: QuerySpec, row_cap: int) -> list[dict]:
        meta = TABLES[spec.table_key]
        view = _qualified(meta["view"], self.schema)
        cols = spec.columns or meta["columns"]
        sel = ", ".join(cols)
        where, binds = self._where(spec)
        order = ""
        if spec.sort_by:
            order = f" ORDER BY {spec.sort_by} {'DESC' if spec.sort_dir == 'desc' else 'ASC'}"
            if not (spec.date_column == spec.sort_by and (spec.date_from or spec.date_to)):
                order += " NULLS LAST"
            if spec.table_key == "testheader" and spec.sort_by == "STARTTIME":
                order += f" , TESTHEADERID {'DESC' if spec.sort_dir == 'desc' else 'ASC'}"
        sql = f"SELECT {sel} FROM {view}{where}{order} FETCH FIRST :cap ROWS ONLY"
        b = dict(binds)
        b["cap"] = row_cap
        _, rows = self._run(sql, b)
        return rows

    def iter_export_rows(self, spec, batch_size=1000):
        """Uncapped export with one consistent query and bounded fetch buffers."""
        meta = TABLES[spec.table_key]
        columns = spec.columns or meta["columns"]
        where, binds = self._where(spec)
        order = ""
        if spec.sort_by:
            direction = "DESC" if spec.sort_dir == "desc" else "ASC"
            order = f" ORDER BY {spec.sort_by} {direction}"
            if not (spec.date_column == spec.sort_by and (spec.date_from or spec.date_to)):
                order += " NULLS LAST"
            if spec.table_key == "testheader" and spec.sort_by == "STARTTIME":
                order += f", TESTHEADERID {direction}"
        sql = f"SELECT {', '.join(columns)} FROM {_qualified(meta['view'], self.schema)}{where}{order}"
        with self._connect() as conn:
            with conn.cursor() as cursor:
                cursor.arraysize = batch_size
                cursor.prefetchrows = batch_size
                cursor.execute(sql, binds)
                names = [column[0] for column in cursor.description]
                while True:
                    batch = cursor.fetchmany(batch_size)
                    if not batch:
                        break
                    for values in batch:
                        yield dict(zip(names, self._clean_row(values)))

    def latest_serials(self, spec, limit):
        """Stream newest runs until enough distinct serials have been found."""
        where, base_binds = self._where(spec)
        columns = TABLES["testheader"]["columns"]
        batch_size = max(1, min(500, self.cfg.MAX_ROW_CAP))
        cursor, seen, latest = None, set(), []
        dated = spec.date_column == "STARTTIME" and bool(spec.date_from or spec.date_to)
        time_order = "STARTTIME DESC" if dated else "STARTTIME DESC NULLS LAST"
        while len(latest) < limit:
            page_where, binds = where, dict(base_binds, page_cap=batch_size)
            if cursor:
                if cursor[0] is None:
                    page_where += " AND STARTTIME IS NULL AND TESTHEADERID < :cursor_id"
                    binds["cursor_id"] = cursor[1]
                else:
                    page_where += " AND (STARTTIME < :cursor_time OR (STARTTIME = :cursor_time AND TESTHEADERID < :cursor_id)" + ("" if dated else " OR STARTTIME IS NULL") + ")"
                    binds.update(cursor_time=cursor[0], cursor_id=cursor[1])
            _, rows = self._run(
                f"SELECT /*+ FIRST_ROWS({batch_size}) */ {', '.join(columns)} FROM {self._header_view()}{page_where} "
                f"ORDER BY {time_order}, TESTHEADERID DESC FETCH FIRST :page_cap ROWS ONLY", binds)
            if not rows:
                break
            for row in rows:
                serial = row.get("SERIALNUMBER")
                if serial in (None, "") or serial in seen:
                    continue
                seen.add(serial)
                latest.append({column: row.get(column) for column in (spec.columns or columns)})
                if len(latest) >= limit:
                    break
            cursor = (rows[-1].get("STARTTIME"), rows[-1]["TESTHEADERID"])
            if len(rows) < batch_size:
                break
        return latest

    def module_components(self, serial, limit, chip=None):
        from ..columns import DIODE_VIEW, DIODE_COLUMNS, DIODE_LINK_COLUMNS
        columns = DIODE_COLUMNS if chip is not None else DIODE_LINK_COLUMNS
        where, binds = "LOT_NO = :module_serial", {"module_serial": serial, "cap": limit}
        if chip is not None:
            where += " AND SERIAL_NUMBER = :chip_serial"
            binds["chip_serial"] = chip
        _, rows = self._run(
            f"SELECT DISTINCT {', '.join(columns)} FROM {DIODE_VIEW} WHERE {where} "
            "ORDER BY SHIP_DATE DESC NULLS LAST, SERIAL_NUMBER FETCH FIRST :cap ROWS ONLY", binds,
            timeout_secs=self.cfg.EXPLORER_RUN_TIMEOUT_SECS)
        return rows

    def header_misc(self, header_id, limit):
        from .spec import Filter
        spec = QuerySpec(table_key="testheadermisc", filters=[Filter("TESTHEADERID", "eq", header_id)])
        where, binds = self._where(spec)
        binds["cap"] = limit
        meta = TABLES["testheadermisc"]
        _, rows = self._run(
            f"SELECT DISTINCT {', '.join(meta['columns'])} FROM {_qualified(meta['view'], self.schema)}{where} "
            "ORDER BY TESTHEADERMISCID FETCH FIRST :cap ROWS ONLY", binds,
            timeout_secs=self.cfg.EXPLORER_RUN_TIMEOUT_SECS)
        return rows

    # -- automatic binning ------------------------------------------------
    def _binning_where(self, alias, filters, prefix):
        families = [filters["family"]] if filters.get("family") else list(self.cfg.PRODUCT_FAMILIES)
        binds = {f"{prefix}_family_{i}": value for i, value in enumerate(families)}
        clauses = [f"{alias}.PRODUCT_LINE IN (" + ", ".join(f":{key}" for key in binds) + ")"]
        if filters.get("date_from"):
            binds[f"{prefix}_from"] = filters["date_from"] + " 00:00:00"
            clauses.append(f"{alias}.BINH_BIN_DATETIME >= TO_DATE(:{prefix}_from, 'YYYY-MM-DD HH24:MI:SS')")
        if filters.get("date_to"):
            binds[f"{prefix}_to"] = filters["date_to"] + " 00:00:00"
            clauses.append(f"{alias}.BINH_BIN_DATETIME < TO_DATE(:{prefix}_to, 'YYYY-MM-DD HH24:MI:SS') + 1")
        if filters.get("serials"):
            names = []
            for i, serial in enumerate(filters["serials"]):
                key = f"{prefix}_serial_{i}"
                names.append(f":{key}")
                binds[key] = serial.upper()
            clauses.append(f"UPPER(TRIM({alias}.SERIAL_NO)) IN (" + ", ".join(names) + ")")
        return " WHERE " + " AND ".join(clauses), binds

    def _binning_table(self, name):
        return _qualified(name, getattr(self.cfg, "BINNING_SCHEMA", "BINNING"))

    def binning_dashboard(self, filters, row_cap):
        from ..binning import RECORD_COLUMNS
        hwhere, hbinds = self._binning_where("h", filters, "bh")
        swhere, sbinds = self._binning_where("s", filters, "bs")
        header = self._binning_table("DB_AUTO_BIN_HEADER")
        summary = self._binning_table("DB_AUTO_BIN_SUMMARY")
        flags = """MAX(CASE WHEN UPPER(TRIM(h.BINH_STATUS)) IN ('PASS','P') THEN 1 ELSE 0 END) HAS_PASS,
                   MAX(CASE WHEN UPPER(TRIM(h.BINH_STATUS)) IN ('FAIL','F') THEN 1 ELSE 0 END) HAS_FAIL"""
        event_ctes = f"""
            WITH event_products AS (
              SELECT h.PRODUCT_LINE, h.VERSION, h.SERIAL_NO, h.BIN_SEQ_NO, h.BINH_BIN_DATETIME,
                     {flags}
              FROM {header} h{hwhere}
              GROUP BY h.PRODUCT_LINE, h.VERSION, h.SERIAL_NO, h.BIN_SEQ_NO, h.BINH_BIN_DATETIME
            ), summary_events AS (
              SELECT DISTINCT s.PRODUCT_LINE, s.VERSION, s.SERIAL_NO, s.BIN_SEQ_NO, s.BINH_BIN_DATETIME
              FROM {summary} s{swhere}
            ), event_flags AS (
              SELECT se.PRODUCT_LINE, se.SERIAL_NO, se.BINH_BIN_DATETIME,
                     NVL(ep.HAS_PASS, 0) HAS_PASS, NVL(ep.HAS_FAIL, 0) HAS_FAIL
              FROM summary_events se LEFT JOIN event_products ep
                ON ep.PRODUCT_LINE = se.PRODUCT_LINE AND ep.VERSION = se.VERSION
               AND ep.SERIAL_NO = se.SERIAL_NO AND ep.BIN_SEQ_NO = se.BIN_SEQ_NO
               AND ep.BINH_BIN_DATETIME = se.BINH_BIN_DATETIME
            )
        """
        combined_binds = {**hbinds, **sbinds}
        daily_sql = event_ctes + """
            , serial_daily AS (
              SELECT TRUNC(BINH_BIN_DATETIME) BIN_DAY, PRODUCT_LINE, SERIAL_NO,
                     MAX(HAS_PASS) HAS_PASS, MAX(HAS_FAIL) HAS_FAIL
              FROM event_flags GROUP BY TRUNC(BINH_BIN_DATETIME), PRODUCT_LINE, SERIAL_NO
            )
            SELECT BIN_DAY, COUNT(*) SERIALS,
                   SUM(CASE WHEN HAS_PASS = 1 OR HAS_FAIL = 1 THEN 1 ELSE 0 END) COMPLETED_SERIALS,
                   SUM(HAS_PASS) PASSED_SERIALS,
                   SUM(CASE WHEN HAS_PASS = 0 AND HAS_FAIL = 0 THEN 1 ELSE 0 END) UNRESOLVED_SERIALS
            FROM serial_daily GROUP BY BIN_DAY ORDER BY BIN_DAY
        """
        _, daily_rows = self._run(daily_sql, combined_binds)
        daily = []
        for row in daily_rows:
            serials = row["SERIALS"] or 0
            completed = row["COMPLETED_SERIALS"] or 0
            passed = row["PASSED_SERIALS"] or 0
            day = row["BIN_DAY"]
            daily.append({"day": day.strftime("%Y-%m-%d") if hasattr(day, "strftime") else str(day)[:10],
                          "serials": serials, "completed_serials": completed, "passed_serials": passed,
                          "unresolved_serials": row["UNRESOLVED_SERIALS"] or 0,
                          "yield": round(100 * passed / completed, 1) if completed else None})

        totals_sql = event_ctes + """
            , serial_flags AS (
              SELECT PRODUCT_LINE, SERIAL_NO, MAX(HAS_PASS) HAS_PASS, MAX(HAS_FAIL) HAS_FAIL
              FROM event_flags GROUP BY PRODUCT_LINE, SERIAL_NO
            )
            SELECT COUNT(*) SERIALS,
                   SUM(CASE WHEN HAS_PASS = 1 OR HAS_FAIL = 1 THEN 1 ELSE 0 END) COMPLETED_SERIALS,
                   SUM(HAS_PASS) PASSED_SERIALS,
                   SUM(CASE WHEN HAS_PASS = 0 AND HAS_FAIL = 0 THEN 1 ELSE 0 END) UNRESOLVED_SERIALS
            FROM serial_flags
        """
        _, total_rows = self._run(totals_sql, combined_binds)
        total_row = total_rows[0] if total_rows else {}
        totals = {"serials": total_row.get("SERIALS") or 0,
                  "completed_serials": total_row.get("COMPLETED_SERIALS") or 0,
                  "passed_serials": total_row.get("PASSED_SERIALS") or 0,
                  "unresolved_serials": total_row.get("UNRESOLVED_SERIALS") or 0}
        totals["yield"] = round(100 * totals["passed_serials"] / totals["completed_serials"], 1) if totals["completed_serials"] else None

        product_sql = f"""
            WITH product_serial AS (
              SELECT h.PRODUCT_LINE, h.SERIAL_NO, h.JDE_PRODUCT_ID,
                     MAX(CASE WHEN UPPER(TRIM(h.BINH_STATUS)) IN ('PASS','P') THEN 1 ELSE 0 END) HAS_PASS,
                     MAX(CASE WHEN UPPER(TRIM(h.BINH_STATUS)) IN ('FAIL','F') THEN 1 ELSE 0 END) HAS_FAIL,
                     MAX(CASE WHEN UPPER(TRIM(h.BINH_STATUS)) IN ('INCOMPLETE DATA','INCOMPLETE','D') THEN 1 ELSE 0 END) HAS_INCOMPLETE
              FROM {header} h{hwhere}
              GROUP BY h.PRODUCT_LINE, h.SERIAL_NO, h.JDE_PRODUCT_ID
            )
            SELECT JDE_PRODUCT_ID,
                   SUM(CASE WHEN HAS_PASS = 1 THEN 1 ELSE 0 END) PASS_COUNT,
                   SUM(CASE WHEN HAS_PASS = 0 AND HAS_FAIL = 1 THEN 1 ELSE 0 END) FAIL_COUNT,
                   SUM(CASE WHEN HAS_PASS = 0 AND HAS_FAIL = 0 AND HAS_INCOMPLETE = 1 THEN 1 ELSE 0 END) INCOMPLETE_COUNT
            FROM product_serial GROUP BY JDE_PRODUCT_ID ORDER BY JDE_PRODUCT_ID
        """
        _, product_rows = self._run(product_sql, hbinds)
        products = []
        for row in product_rows:
            passed, failed = row["PASS_COUNT"] or 0, row["FAIL_COUNT"] or 0
            resolved = passed + failed
            products.append({"jde_product_id": row["JDE_PRODUCT_ID"], "pass_count": passed,
                             "fail_count": failed, "incomplete_count": row["INCOMPLETE_COUNT"] or 0,
                             "resolved_count": resolved,
                             "pass_rate": round(100 * passed / resolved, 1) if resolved else None})
        records, capped = self._binning_records(filters, row_cap + 1)
        return {"summary": totals, "daily": daily, "products": products,
                "records": records[:row_cap], "capped": capped, "row_cap": row_cap,
                "columns": RECORD_COLUMNS}

    def _binning_records(self, filters, limit=None):
        columns = ["PRODUCT_LINE", "VERSION", "LOT_NO", "SERIAL_NO", "JDE_PRODUCT_ID",
                   "BINH_BIN_DATETIME", "BINH_STATUS", "BIN_RULE", "BATCHSEQ", "BIN_SEQ_NO"]
        where, binds = self._binning_where("h", filters, "br")
        history_where, history_binds = self._binning_where("his", filters, "brh")
        status = filters.get("status")
        if status in ("PASS", "FAIL"):
            where += " AND UPPER(TRIM(h.BINH_STATUS)) IN (:br_status_long, :br_status_short)"
            binds.update(br_status_long=status, br_status_short=status[0])
        binds.update(history_binds)
        history = self._binning_table("DB_AUTO_BIN_HISTORY")
        history_join = f"""LEFT JOIN (
            SELECT his.PRODUCT_LINE, his.VERSION, his.SERIAL_NO, his.BIN_SEQ_NO,
                   his.BINH_BIN_DATETIME, his.JDE_PRODUCT_ID, MAX(his.BIN_RULE) BIN_RULE
            FROM {history} his{history_where}
            GROUP BY his.PRODUCT_LINE, his.VERSION, his.SERIAL_NO, his.BIN_SEQ_NO,
                     his.BINH_BIN_DATETIME, his.JDE_PRODUCT_ID
        ) hist ON hist.PRODUCT_LINE = h.PRODUCT_LINE AND hist.VERSION = h.VERSION
          AND hist.SERIAL_NO = h.SERIAL_NO AND hist.BIN_SEQ_NO = h.BIN_SEQ_NO
          AND hist.BINH_BIN_DATETIME = h.BINH_BIN_DATETIME AND hist.JDE_PRODUCT_ID = h.JDE_PRODUCT_ID"""
        select = ["h.PRODUCT_LINE", "h.VERSION", "h.LOT_NO", "h.SERIAL_NO", "h.JDE_PRODUCT_ID",
                  "h.BINH_BIN_DATETIME", "h.BINH_STATUS", "NVL(h.RULE_DESC, hist.BIN_RULE) BIN_RULE",
                  "h.BATCHSEQ", "h.BIN_SEQ_NO"]
        sql = f"SELECT {', '.join(select)} FROM {self._binning_table('DB_AUTO_BIN_HEADER')} h {history_join}{where} ORDER BY h.BINH_BIN_DATETIME DESC, h.SERIAL_NO, h.JDE_PRODUCT_ID"
        if limit is not None:
            binds["br_cap"] = limit
            sql += " FETCH FIRST :br_cap ROWS ONLY"
        _, rows = self._run(sql, binds)
        return rows, bool(limit is not None and len(rows) >= limit)

    def iter_binning_records(self, filters, batch_size=1000):
        columns = ["PRODUCT_LINE", "VERSION", "LOT_NO", "SERIAL_NO", "JDE_PRODUCT_ID",
                   "BINH_BIN_DATETIME", "BINH_STATUS", "BIN_RULE", "BATCHSEQ", "BIN_SEQ_NO"]
        where, binds = self._binning_where("h", filters, "be")
        history_where, history_binds = self._binning_where("his", filters, "beh")
        status = filters.get("status")
        if status in ("PASS", "FAIL"):
            where += " AND UPPER(TRIM(h.BINH_STATUS)) IN (:be_status_long, :be_status_short)"
            binds.update(be_status_long=status, be_status_short=status[0])
        binds.update(history_binds)
        history = self._binning_table("DB_AUTO_BIN_HISTORY")
        history_join = f"""LEFT JOIN (
            SELECT his.PRODUCT_LINE, his.VERSION, his.SERIAL_NO, his.BIN_SEQ_NO,
                   his.BINH_BIN_DATETIME, his.JDE_PRODUCT_ID, MAX(his.BIN_RULE) BIN_RULE
            FROM {history} his{history_where}
            GROUP BY his.PRODUCT_LINE, his.VERSION, his.SERIAL_NO, his.BIN_SEQ_NO,
                     his.BINH_BIN_DATETIME, his.JDE_PRODUCT_ID
        ) hist ON hist.PRODUCT_LINE = h.PRODUCT_LINE AND hist.VERSION = h.VERSION
          AND hist.SERIAL_NO = h.SERIAL_NO AND hist.BIN_SEQ_NO = h.BIN_SEQ_NO
          AND hist.BINH_BIN_DATETIME = h.BINH_BIN_DATETIME AND hist.JDE_PRODUCT_ID = h.JDE_PRODUCT_ID"""
        select = ["h.PRODUCT_LINE", "h.VERSION", "h.LOT_NO", "h.SERIAL_NO", "h.JDE_PRODUCT_ID",
                  "h.BINH_BIN_DATETIME", "h.BINH_STATUS", "NVL(h.RULE_DESC, hist.BIN_RULE) BIN_RULE",
                  "h.BATCHSEQ", "h.BIN_SEQ_NO"]
        sql = f"SELECT {', '.join(select)} FROM {self._binning_table('DB_AUTO_BIN_HEADER')} h {history_join}{where} ORDER BY h.BINH_BIN_DATETIME DESC, h.SERIAL_NO, h.JDE_PRODUCT_ID"
        with self._connect() as conn:
            with conn.cursor() as cursor:
                cursor.arraysize = batch_size
                cursor.prefetchrows = batch_size
                cursor.execute(sql, binds)
                names = [column[0] for column in cursor.description]
                while True:
                    batch = cursor.fetchmany(batch_size)
                    if not batch:
                        break
                    for values in batch:
                        yield dict(zip(names, self._clean_row(values)))

    # -- custom query ------------------------------------------------------
    def run_custom(self, raw_sql: str, binds: dict, row_cap: int, timeout_secs=None) -> dict:
        from ..security import named_bind_names, QueryExecutionError
        validated = validate_select(raw_sql)
        occupied = set(named_bind_names(validated.sql)) | {str(key).lower() for key in (binds or {})}
        cap_name = "liteview_result_cap"
        while cap_name.lower() in occupied:
            cap_name += "_"
        wrapped = f"SELECT * FROM (\n{validated.sql}\n) FETCH FIRST :{cap_name} ROWS ONLY"
        values = dict(binds or {})
        values[cap_name] = row_cap + 1
        try:
            columns, fetched = self._run(wrapped, values, timeout_secs=timeout_secs)
        except Exception as error:
            message = str(error)
            if any(code in message for code in ("DPY-4024", "ORA-01013", "DPI-1067")):
                raise QueryExecutionError("Query timed out. Add a serial, step ID or date filter, or increase the timeout within the allowed limit.", 504) from error
            raise QueryExecutionError(message) from error
        if len(set(columns)) != len(columns):
            raise QueryExecutionError("Duplicate result column names. Give each selected column a unique alias.")
        rows = fetched[:row_cap]
        return {"rows": rows, "columns": columns, "total": len(rows),
                "row_cap": row_cap, "capped": len(fetched) > row_cap, "sql": validated.sql}

    # -- lookups -----------------------------------------------------------
    def lookups(self) -> dict:
        # Cache the full lookups payload so it runs ONCE, not on every page.
        # Reference-catalog queries (families/parts/operations/steps/parameters)
        # are individually fast, but caching still helps under concurrent load.
        import time as _time
        ttl = int(getattr(self.cfg, "LOOKUPS_CACHE_SECS", 300) or 0)
        now = _time.time()
        cached = getattr(self, "_lookups_cache", None)
        if cached and ttl > 0 and (now - cached[0]) < ttl:
            return cached[1]

        import logging
        log = logging.getLogger("mtds.oracle")

        # Helper that runs one DISTINCT-from-reference query in isolation. On
        # error returns [] (the page still loads).
        def _ref_distinct(label, view, col, extra_clauses=None, extra_binds=None):
            extra_clauses = extra_clauses or []
            extra_binds = extra_binds or {}
            v = _qualified(view, self.schema)
            if view.lower().split(".")[-1] in {TABLES[k]["view"].lower() for k in TABLES} | {self.ref_view_product.lower().split(".")[-1]}:
                scope, scope_binds = self._family_scope()
                extra_clauses = extra_clauses + scope
                extra_binds = dict(extra_binds, **scope_binds)
            where = [f"{col} IS NOT NULL"] + extra_clauses
            sql = (f"SELECT DISTINCT {col} AS V FROM {v} WHERE "
                   + " AND ".join(where)
                   + f" ORDER BY {col} FETCH FIRST 20000 ROWS ONLY")
            t0 = _time.time()
            try:
                _, rows = self._run(sql, dict(extra_binds))
                vals = [r["V"] for r in rows]
                log.info("lookups.%s: %d values in %.2fs (from %s)",
                         label, len(vals), _time.time() - t0, view)
                return vals
            except Exception as e:
                log.error("lookups.%s FAILED after %.2fs (from %s): %s",
                          label, _time.time() - t0, view, e)
                return []

        out = {}
        from_facts = bool(getattr(self.cfg, "LOOKUPS_FROM_FACTS", True))
        # Bare view names — _ref_distinct qualifies with the schema itself, so
        # passing an already-qualified name would double it (TDS.TDS.view).
        header_view = TABLES["testheader"]["view"]
        step_view = TABLES["testheaderstep"]["view"]
        days = int(getattr(self.cfg, "LOOKBACK_DAYS", 0) or 0)
        # A shared lookback clause keeps these DISTINCT scans bounded (index
        # range scan) instead of scanning the whole fact view.
        lb_cl, lb_bn = [], {}
        if days > 0:
            lb_cl = ["STARTTIME > SYSDATE - NUMTODSINTERVAL(:lookback, 'DAY')"]
            lb_bn = {"lookback": days}

        if from_facts:
            # ------ dimensions sourced from the fact views ------------------
            # testheader_v carries family/part/operation/station/operator;
            # testheaderstep_v carries the step (OPERATIONSTEPNAME). Parameters
            # have no column on either header view, so they still come from the
            # measurement view below.
            out["families"]   = _ref_distinct("families", header_view, "PRODUCTFAMILYNAME", lb_cl, lb_bn)
            out["parts"]      = _ref_distinct("parts", header_view, "PARTNUMBER", lb_cl, lb_bn)
            out["operations"] = _ref_distinct("operations", header_view, "OPERATIONNAME", lb_cl, lb_bn)
            out["steps"]      = _ref_distinct("steps", step_view, "OPERATIONSTEPNAME", lb_cl, lb_bn)
            out["stations"]   = _ref_distinct("stations", header_view, "TESTSTATION", lb_cl, lb_bn)
            out["operators"]  = _ref_distinct("operators", header_view, "OPERATORID", lb_cl, lb_bn)
            # Parameters are sourced from the (huge) measurement view, which
            # makes the DISTINCT scan expensive. Defer it unless explicitly
            # requested — pages that need the list (Trend) call the dependent
            # lookups endpoint with include_parameters=1 instead, which caches
            # per-selection. Pages that don't need it (Dashboard, Yield,
            # Explorer) avoid the 30–60s scan entirely.
            if bool(getattr(self.cfg, "LOOKUPS_DEFER_PARAMETERS", True)):
                out["parameters"] = []
            else:
                out["parameters"] = self._distinct_parameters(None)
        else:
            # ------ catalog dimensions from reference tables ----------------
            out["families"]   = _ref_distinct("families", self.ref_view_product, "PRODUCTFAMILYNAME")
            out["parts"]      = _ref_distinct("parts", self.ref_view_product, "PARTNUMBER")
            out["operations"] = _ref_distinct("operations", self.ref_view_opstep, "OPERATIONNAME")
            out["steps"]      = _ref_distinct("steps", self.ref_view_opstep, "OPERATIONSTEPNAME")
            out["parameters"] = _ref_distinct("parameters", self.ref_view_parameter, "PARAMETERNAME")
            out["stations"]   = _ref_distinct("stations", header_view, "TESTSTATION", lb_cl, lb_bn)
            out["operators"]  = _ref_distinct("operators", header_view, "OPERATORID", lb_cl, lb_bn)

        out["families"] = list(self._family_scope()[1].values())
        out["route"] = OPERATION_ROUTE

        self._lookups_cache = (now, out)
        return out

    def _distinct_parameters(self, sel: dict | None) -> list:
        """Distinct PARAMETERNAME from the measurement view, narrowed by the
        UPSTREAM filters in hierarchy order:
            productfamily > product(part) > operation > operationstep > PARAMETER
        Station/operator are DOWNSTREAM of parameter, so they do not narrow it.
        Bounded by PARAM_LOOKBACK_DAYS only when the selection isn't already
        selective, so it stays an index range scan rather than a full-view
        DISTINCT."""
        import logging, time as _time
        log = logging.getLogger("mtds.oracle")
        if not bool(getattr(self.cfg, "PARAM_LOOKUP_ENABLED", True)):
            return []
        sel = sel or {}
        view = self._meas_view()
        clauses = ["PARAMETERNAME IS NOT NULL"]
        scope, binds = self._family_scope()
        clauses += scope
        if sel.get("family"):
            clauses.append("PRODUCTFAMILYNAME = :s_fam")
            binds["s_fam"] = str(sel["family"])
        if sel.get("part") not in (None, "", "all"):
            clauses.append("TO_CHAR(PARTNUMBER) = :s_part")
            binds["s_part"] = str(sel["part"]).strip()
        if sel.get("operation"):
            clauses.append("OPERATIONNAME = :s_op")
            binds["s_op"] = str(sel["operation"])
        if sel.get("step"):
            clauses.append("OPERATIONSTEPNAME = :s_step")
            binds["s_step"] = str(sel["step"])
        # Bound the scan by a recent window only when nothing upstream narrows it
        # (otherwise the predicate is already selective and the bound is moot).
        narrowed = any(sel.get(k) not in (None, "", "all")
                       for k in ("family", "part", "operation", "step"))
        if not narrowed:
            days = int(getattr(self.cfg, "PARAM_LOOKBACK_DAYS", 0) or 0)
            if days > 0:
                clauses.append("STARTTIME > SYSDATE - NUMTODSINTERVAL(:plb, 'DAY')")
                binds["plb"] = days
        sql = (f"SELECT DISTINCT PARAMETERNAME AS V FROM {view} "
               f"WHERE {' AND '.join(clauses)} "
               f"ORDER BY PARAMETERNAME FETCH FIRST 20000 ROWS ONLY")
        t0 = _time.time()
        try:
            _, rows = self._run(sql, binds)
            vals = [r["V"] for r in rows]
            log.info("_distinct_parameters: %d values in %.2fs (sel=%s)",
                     len(vals), _time.time() - t0,
                     {k: v for k, v in sel.items() if v})
            return vals
        except Exception as e:
            log.error("_distinct_parameters FAILED after %.2fs: %s",
                      _time.time() - t0, e)
            return []

    def dependent_lookups(self, selected: dict) -> dict:
        """Cascading-filter options.

        Two sourcing modes (toggle via MTDS_LOOKUPS_FROM_FACTS):

        * from_facts=True (default): every dropdown is a DISTINCT over the fact
          views — testheader_v for family/part/operation/station/operator and
          testheaderstep_v for the step — each narrowed by the *other* current
          selections via co-occurrence. This gives a true cross-cascade
          (e.g. picking a family narrows operations to those actually run for
          it) and never disagrees with the data the rest of the app shows.
          All scans are bounded by LOOKBACK_DAYS to stay index range scans.

        * from_facts=False: the original reference-catalog behavior
          (PRODUCTDATA_V / OPERATIONSTEP_V), where family↔part and
          operation↔step are linked but family does not narrow operations.

        Either way a column is not constrained by its own current value, and on
        error a single column returns [] while the rest still render."""
        import logging, time as _time
        log = logging.getLogger("mtds.oracle")
        sel = selected or {}

        def _v(name):
            return _qualified(name, self.schema)

        def _run_distinct(label, sql, binds):
            t0 = _time.time()
            try:
                _, rows = self._run(sql, binds)
                vals = [r["V"] for r in rows]
                log.info("dependent_lookups.%s: %d values in %.2fs",
                         label, len(vals), _time.time() - t0)
                return vals
            except Exception as e:
                log.error("dependent_lookups.%s FAILED after %.2fs: %s",
                          label, _time.time() - t0, e)
                return []

        from_facts = bool(getattr(self.cfg, "LOOKUPS_FROM_FACTS", True))
        days = int(getattr(self.cfg, "LOOKBACK_DAYS", 0) or 0)

        if from_facts:
            header_v = _v(TABLES["testheader"]["view"])
            step_v = _v(TABLES["testheaderstep"]["view"])

            def _lb(prefix):
                # Returns (clause, binds) for the lookback bound on this view.
                if days <= 0:
                    return "", {}
                bn = f"{prefix}_lb"
                return (f" AND STARTTIME > SYSDATE - NUMTODSINTERVAL(:{bn}, 'DAY')",
                        {bn: days})

            def header_filters(prefix, ignore):
                """Co-occurrence filters on testheader_v for every selected
                dimension except `ignore` (the column being listed)."""
                cl, bn = self._family_scope()
                if ignore != "family" and sel.get("family"):
                    cl.append(f"PRODUCTFAMILYNAME = :{prefix}_fam"); bn[f"{prefix}_fam"] = str(sel["family"])
                if ignore != "part" and sel.get("part") not in (None, "", "all"):
                    cl.append(f"TO_CHAR(PARTNUMBER) = :{prefix}_part"); bn[f"{prefix}_part"] = str(sel["part"]).strip()
                if ignore != "operation" and sel.get("operation"):
                    cl.append(f"OPERATIONNAME = :{prefix}_op"); bn[f"{prefix}_op"] = str(sel["operation"])
                if ignore != "station" and sel.get("station"):
                    cl.append(f"TESTSTATION = :{prefix}_stn"); bn[f"{prefix}_stn"] = str(sel["station"])
                if ignore != "operator" and sel.get("operator"):
                    cl.append(f"OPERATORID = :{prefix}_opr"); bn[f"{prefix}_opr"] = str(sel["operator"])
                return cl, bn

            def header_distinct(label, col, ignore):
                cl, bn = header_filters(label, ignore)
                lb_cl, lb_bn = _lb(label)
                where = " AND ".join([f"{col} IS NOT NULL"] + cl)
                bn.update(lb_bn)
                sql = (f"SELECT DISTINCT {col} AS V FROM {header_v} "
                       f"WHERE {where}{lb_cl} "
                       f"ORDER BY {col} FETCH FIRST 20000 ROWS ONLY")
                return _run_distinct(label, sql, bn)

            families  = header_distinct("families", "PRODUCTFAMILYNAME", "family")
            parts     = header_distinct("parts", "PARTNUMBER", "part")
            operations = header_distinct("operations", "OPERATIONNAME", "operation")
            stations  = header_distinct("stations", "TESTSTATION", "station")
            operators = header_distinct("operators", "OPERATORID", "operator")

            # Steps: from testheaderstep_v, narrowed by the current operation
            # (and family/part where present) via co-occurrence on that view.
            step_cl, step_bn = self._family_scope()
            if sel.get("operation"):
                step_cl.append("OPERATIONNAME = :st_op"); step_bn["st_op"] = str(sel["operation"])
            if sel.get("family"):
                step_cl.append("PRODUCTFAMILYNAME = :st_fam"); step_bn["st_fam"] = str(sel["family"])
            if sel.get("part") not in (None, "", "all"):
                step_cl.append("TO_CHAR(PARTNUMBER) = :st_part"); step_bn["st_part"] = str(sel["part"]).strip()
            lb_cl, lb_bn = _lb("step")
            step_bn.update(lb_bn)
            steps = _run_distinct("steps",
                f"SELECT DISTINCT OPERATIONSTEPNAME AS V FROM {step_v} "
                f"WHERE {' AND '.join(['OPERATIONSTEPNAME IS NOT NULL'] + step_cl)}{lb_cl} "
                f"ORDER BY OPERATIONSTEPNAME FETCH FIRST 20000 ROWS ONLY", step_bn)

            return {
                "families": list(self._family_scope()[1].values()), "parts": parts,
                "operations": operations, "steps": steps,
                "stations": stations, "operators": operators,
                "route": OPERATION_ROUTE,
            }

        # ---------- reference-catalog mode (original behavior) -------------
        # ---- families: narrowed by part (via PRODUCTDATA_V) only ----------
        prod_v = _v(self.ref_view_product)
        families_clauses = ["PRODUCTFAMILYNAME IS NOT NULL"]
        scope, families_binds = self._family_scope()
        families_clauses += scope
        if sel.get("part") not in (None, "", "all"):
            families_clauses.append("TO_CHAR(PARTNUMBER) = :s_part")
            families_binds["s_part"] = str(sel["part"]).strip()
        families = _run_distinct("families",
            f"SELECT DISTINCT PRODUCTFAMILYNAME AS V FROM {prod_v} "
            f"WHERE {' AND '.join(families_clauses)} "
            f"ORDER BY PRODUCTFAMILYNAME FETCH FIRST 20000 ROWS ONLY", families_binds)

        # ---- parts: narrowed by family (via PRODUCTDATA_V) only -----------
        parts_clauses = ["PARTNUMBER IS NOT NULL"]
        scope, parts_binds = self._family_scope()
        parts_clauses += scope
        if sel.get("family"):
            parts_clauses.append("PRODUCTFAMILYNAME = :s_family")
            parts_binds["s_family"] = str(sel["family"])
        parts = _run_distinct("parts",
            f"SELECT DISTINCT PARTNUMBER AS V FROM {prod_v} "
            f"WHERE {' AND '.join(parts_clauses)} "
            f"ORDER BY PARTNUMBER FETCH FIRST 20000 ROWS ONLY", parts_binds)

        # ---- operations: narrowed by step (via OPERATIONSTEP_V) only ------
        opstep_v = _v(self.ref_view_opstep)
        ops_clauses = ["OPERATIONNAME IS NOT NULL"]
        ops_binds = {}
        if sel.get("step"):
            ops_clauses.append("OPERATIONSTEPNAME = :s_step")
            ops_binds["s_step"] = str(sel["step"])
        operations = _run_distinct("operations",
            f"SELECT DISTINCT OPERATIONNAME AS V FROM {opstep_v} "
            f"WHERE {' AND '.join(ops_clauses)} "
            f"ORDER BY OPERATIONNAME FETCH FIRST 20000 ROWS ONLY", ops_binds)

        # ---- steps: narrowed by operation (via OPERATIONSTEP_V) ----------
        steps_clauses = ["OPERATIONSTEPNAME IS NOT NULL"]
        steps_binds = {}
        if sel.get("operation"):
            steps_clauses.append("OPERATIONNAME = :s_op")
            steps_binds["s_op"] = str(sel["operation"])
        steps = _run_distinct("steps",
            f"SELECT DISTINCT OPERATIONSTEPNAME AS V FROM {opstep_v} "
            f"WHERE {' AND '.join(steps_clauses)} "
            f"ORDER BY OPERATIONSTEPNAME FETCH FIRST 20000 ROWS ONLY", steps_binds)

        # ---- stations/operators: still from testheader_v ------------------
        # No reference link; same lookback-bounded query as in lookups().
        header_v = _v(TABLES["testheader"]["view"])
        time_clause = ""
        time_binds = {}
        if days > 0:
            time_clause = " AND STARTTIME > SYSDATE - NUMTODSINTERVAL(:lookback, 'DAY')"
            time_binds["lookback"] = days
        stations = _run_distinct("stations",
            f"SELECT DISTINCT TESTSTATION AS V FROM {header_v} "
            f"WHERE TESTSTATION IS NOT NULL{time_clause} "
            f"ORDER BY TESTSTATION FETCH FIRST 5000 ROWS ONLY", dict(time_binds))
        operators = _run_distinct("operators",
            f"SELECT DISTINCT OPERATORID AS V FROM {header_v} "
            f"WHERE OPERATORID IS NOT NULL{time_clause} "
            f"ORDER BY OPERATORID FETCH FIRST 5000 ROWS ONLY", dict(time_binds))

        return {
            "families": list(self._family_scope()[1].values()), "parts": parts,
            "operations": operations, "steps": steps,
            "stations": stations, "operators": operators,
            "route": OPERATION_ROUTE,
        }

    def dependent_parameters(self, selected: dict) -> dict:
        """Distinct PARAMETERNAME for the current operation/step selection.
        One-way: operation → parameter, step → parameter. Selecting a parameter
        does NOT narrow the other dropdowns. Family/part/station/operator do
        not narrow this list (parameters relate to operation/step only).

        Source: the measurement view when LOOKUPS_FROM_FACTS (default), else
        the PARAMETER_V reference view."""
        import logging, time as _time
        log = logging.getLogger("mtds.oracle")
        sel = selected or {}
        if bool(getattr(self.cfg, "LOOKUPS_FROM_FACTS", True)):
            return {"parameters": self._distinct_parameters(sel)}
        v = _qualified(self.ref_view_parameter, self.schema)
        clauses = ["PARAMETERNAME IS NOT NULL"]
        binds = {}
        if sel.get("operation"):
            clauses.append("OPERATIONNAME = :s_op")
            binds["s_op"] = str(sel["operation"])
        if sel.get("step"):
            clauses.append("OPERATIONSTEPNAME = :s_step")
            binds["s_step"] = str(sel["step"])
        sql = (f"SELECT DISTINCT PARAMETERNAME AS V FROM {v} "
               f"WHERE {' AND '.join(clauses)} "
               f"ORDER BY PARAMETERNAME FETCH FIRST 20000 ROWS ONLY")
        t0 = _time.time()
        try:
            _, rows = self._run(sql, binds)
            vals = [r["V"] for r in rows]
            log.info("dependent_parameters: %d values in %.2fs (selections=%s)",
                     len(vals), _time.time() - t0,
                     {k: v for k, v in sel.items() if v not in (None, "", "all")})
            return {"parameters": vals}
        except Exception as e:
            log.error("dependent_parameters FAILED after %.2fs: %s",
                      _time.time() - t0, e)
            return {"parameters": []}

    # =====================================================================
    # Analytics — parameterized GROUP BY / window aggregations on the views.
    # Every method builds a bound WHERE from the same analytics-filter dict the
    # fixture backend uses, and returns the identical JSON shape so the
    # frontend is backend-agnostic.
    # =====================================================================
    def _analytics_where(self, f: dict, view_has_result: bool = True,
                         extra_param: str = None):
        """Build a bound WHERE for the header (or measurement) views.

        Filters: family / part / operation / station / operator / date range,
        plus an optional PARAMETERNAME (for measurement-view analytics).
        Returns (where_sql, binds).
        """
        clauses, binds = self._family_scope()
        f = f or {}
        for key, column in (("serial", "SERIALNUMBER"), ("parameter_id", "PARAMETERID"), ("operationstep_id", "OPERATIONSTEPID"), ("temperature", "TEMPERATURE")):
            if f.get(key) is not None and f.get(key) != "":
                clauses.append(f"{column} = :{key}")
                binds[key] = f[key]
        if f.get("family"):
            clauses.append("PRODUCTFAMILYNAME = :family")
            binds["family"] = f["family"]
        if f.get("part") not in (None, "", "all"):
            # Compare as TEXT to avoid ORA-01722 (PARTNUMBER may be VARCHAR or
            # contain non-numeric values in the view).
            clauses.append("TO_CHAR(PARTNUMBER) = :part")
            binds["part"] = str(f["part"]).strip()
        if f.get("operation"):
            clauses.append("OPERATIONNAME = :operation")
            binds["operation"] = f["operation"]
        if f.get("step"):
            clauses.append("OPERATIONSTEPNAME = :step")
            binds["step"] = f["step"]
        if f.get("station"):
            clauses.append("TESTSTATION = :station")
            binds["station"] = f["station"]
        if f.get("operator"):
            clauses.append("OPERATORID = :operator")
            binds["operator"] = f["operator"]
        if f.get("date_from"):
            clauses.append(f"STARTTIME >= {_date_expr('date_from')}")
            binds["date_from"] = _norm_dt(f["date_from"])
        if f.get("date_to"):
            clauses.append(f"STARTTIME <= {_date_expr('date_to')}")
            binds["date_to"] = _norm_dt(f["date_to"])
        # When no explicit date range, fall back to a lookback window so the
        # analytics mirror the same recent slice as the dropdowns. A caller may
        # force a specific window via '_force_lookback_days' (e.g. the trend
        # plot, which must always be bounded to stay fast).
        if not f.get("_latest") and not f.get("date_from") and not f.get("date_to"):
            days = int(f.get("_force_lookback_days")
                       or getattr(self.cfg, "LOOKBACK_DAYS", 0) or 0)
            if days > 0:
                clauses.append("STARTTIME > SYSDATE - NUMTODSINTERVAL(:lookback, 'DAY')")
                binds["lookback"] = days
        if extra_param:
            clauses.append("PARAMETERNAME = :parameter")
            binds["parameter"] = extra_param
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return where, binds

    def _header_view(self):
        return _qualified(TABLES["testheader"]["view"], self.schema)

    def _meas_view(self):
        return _qualified(TABLES["measurement"]["view"], self.schema)

    def _dashboard_source(self, where):
        # Preserve the selective ordered view access path before aggregation.
        # Merging these blocks caused full-view plans and 60-second timeouts.
        return ("(SELECT TESTHEADERID, SERIALNUMBER, OPERATIONNAME, STARTTIME, "
                "ENDTIME, RESULT, TESTSTATION FROM " + self._header_view() + where +
                " ORDER BY STARTTIME DESC) dashboard_rows")

    def dashboard(self, f: dict) -> dict:
        view = self._header_view()
        where, binds = self._analytics_where(f)
        view = self._dashboard_source(where)
        where = ""

        # KPIs.
        _, kpi = self._run(
            f"SELECT /*+ NO_MERGE(dashboard_rows) */ COUNT(*) AS TOTAL_RUNS, "
            f"COUNT(DISTINCT SERIALNUMBER) AS SERIALS, "
            f"SUM(CASE WHEN UPPER(TRIM(RESULT)) IN ('PASSED','PASS','DONE') THEN 1 ELSE 0 END) AS PASSED "
            f"FROM {view}{where}", dict(binds))
        total_runs = kpi[0]["TOTAL_RUNS"] or 0
        serials = kpi[0]["SERIALS"] or 0
        passed = kpi[0]["PASSED"] or 0

        # By operation: counts + median cycle time (minutes).
        _, oprows = self._run(
            f"SELECT /*+ NO_MERGE(dashboard_rows) */ OPERATIONNAME, COUNT(*) AS TOT, "
            f"SUM(CASE WHEN UPPER(TRIM(RESULT)) IN ('PASSED','PASS','DONE') THEN 1 ELSE 0 END) AS PAS, "
            f"MEDIAN(CASE WHEN ENDTIME >= STARTTIME THEN (CAST(ENDTIME AS DATE) - CAST(STARTTIME AS DATE)) * 24 * 60 END) AS MED_MIN "
            f"FROM {view}{where} GROUP BY OPERATIONNAME ORDER BY TOT DESC",
            dict(binds))
        by_operation = []
        for r in oprows:
            tot = r["TOT"] or 0
            pas = r["PAS"] or 0
            med = r["MED_MIN"]
            by_operation.append({
                "operation": r["OPERATIONNAME"], "total": tot, "passed": pas,
                "failed": tot - pas,
                "pass_rate": round(100 * pas / tot, 2) if tot else None,
                "median_cycle_min": round(med, 6) if med is not None else None,
            })

        # Daily volume + yield.
        _, drows = self._run(
            f"SELECT /*+ NO_MERGE(dashboard_rows) */ TO_CHAR(TRUNC(STARTTIME), 'YYYY-MM-DD') AS DAY, "
            f"COUNT(*) AS RUNS, "
            f"SUM(CASE WHEN UPPER(TRIM(RESULT)) IN ('PASSED','PASS','DONE') THEN 1 ELSE 0 END) AS PAS "
            f"FROM {view}{where} GROUP BY TRUNC(STARTTIME) ORDER BY TRUNC(STARTTIME)",
            dict(binds))
        daily = [{
            "day": r["DAY"], "runs": r["RUNS"] or 0,
            "yield": round(100 * (r["PAS"] or 0) / r["RUNS"], 2) if r["RUNS"] else None,
        } for r in drows]

        # Top failing stations.
        _, srows = self._run(
            f"SELECT /*+ NO_MERGE(dashboard_rows) */ TESTSTATION, COUNT(*) AS TOT, "
            f"SUM(CASE WHEN UPPER(TRIM(RESULT)) IN ('FAILED','FAIL') THEN 1 ELSE 0 END) AS FAILED "
            f"FROM {view}{where} GROUP BY TESTSTATION "
            f"HAVING SUM(CASE WHEN UPPER(TRIM(RESULT)) IN ('FAILED','FAIL') THEN 1 ELSE 0 END) > 0 "
            f"ORDER BY FAILED DESC FETCH FIRST 10 ROWS ONLY", dict(binds))
        top_fail_stations = [{
            "station": str(r["TESTSTATION"]) if r["TESTSTATION"] is not None else "(none)",
            "failed": r["FAILED"] or 0, "total": r["TOT"] or 0,
            "fail_rate": round(100 * (r["FAILED"] or 0) / r["TOT"], 2) if r["TOT"] else 0,
        } for r in srows]

        fpy = self._first_pass_yield(f)
        return {
            "kpis": {
                "units_tested": serials,
                "total_runs": total_runs,
                "distinct_serials": serials,
                "overall_pass_rate": round(100 * passed / total_runs, 2) if total_runs else None,
                "first_pass_yield": fpy["overall"],
            },
            "by_operation": by_operation,
            "daily": daily,
            "top_failing_operations": sorted(
                [o for o in by_operation if o["failed"] > 0],
                key=lambda x: x["failed"], reverse=True)[:10],
            "top_failing_stations": top_fail_stations,
            "first_pass_yield_by_op": fpy["by_op"],
        }

    def _first_pass_yield(self, f: dict) -> dict:
        """First-pass vs final yield per operation, computed with a window
        function that picks each unit's earliest attempt per operation."""
        view = self._header_view()
        where, binds = self._analytics_where(f)
        view = self._dashboard_source(where)
        where = ""
        # Rank attempts within (serial, operation) by start time; the rn=1 row
        # is the first attempt. final_pass = any pass for that unit+op.
        sql = (
            f"SELECT OPERATIONNAME, "
            f"COUNT(*) AS UNITS, "
            f"SUM(CASE WHEN UPPER(TRIM(FIRST_RESULT)) IN ('PASSED','PASS','DONE') THEN 1 ELSE 0 END) AS FIRST_PASS, "
            f"SUM(CASE WHEN ANY_PASS=1 THEN 1 ELSE 0 END) AS FINAL_PASS "
            f"FROM ("
            f"  SELECT /*+ NO_MERGE(dashboard_rows) */ SERIALNUMBER, OPERATIONNAME, "
            f"    MIN(RESULT) KEEP (DENSE_RANK FIRST ORDER BY STARTTIME) AS FIRST_RESULT, "
            f"    MAX(CASE WHEN UPPER(TRIM(RESULT)) IN ('PASSED','PASS','DONE') THEN 1 ELSE 0 END) AS ANY_PASS "
            f"  FROM {view}{where} "
            f"  GROUP BY SERIALNUMBER, OPERATIONNAME"
            f") GROUP BY OPERATIONNAME ORDER BY OPERATIONNAME")
        _, rows = self._run(sql, dict(binds))
        by_op, tot_first, tot_pass = [], 0, 0
        for r in rows:
            units = r["UNITS"] or 0
            fp = r["FIRST_PASS"] or 0
            fin = r["FINAL_PASS"] or 0
            tot_first += units
            tot_pass += fp
            by_op.append({
                "operation": r["OPERATIONNAME"], "units": units,
                "first_pass": round(100 * fp / units, 2) if units else None,
                "final_yield": round(100 * fin / units, 2) if units else None,
            })
        return {
            "overall": round(100 * tot_pass / tot_first, 2) if tot_first else None,
            "by_op": by_op,
        }

    def yield_matrix(self, f: dict, group: str = "day") -> dict:
        view = self._header_view()
        where, binds = self._analytics_where(f)
        if group == "station":
            col_expr = "TESTSTATION"
        else:
            col_expr = "TO_CHAR(TRUNC(STARTTIME), 'YYYY-MM-DD')"
        sql = (
            f"SELECT OPERATIONNAME, {col_expr} AS CK, COUNT(*) AS TOT, "
            f"SUM(CASE WHEN UPPER(TRIM(RESULT)) IN ('PASSED','PASS','DONE') THEN 1 ELSE 0 END) AS PAS "
            f"FROM {view}{where} GROUP BY OPERATIONNAME, {col_expr}")
        _, rows = self._run(sql, dict(binds))
        cells = {}
        col_keys, ops = set(), set()
        for r in rows:
            op = r["OPERATIONNAME"]
            ck = str(r["CK"]) if r["CK"] is not None else "(none)"
            ops.add(op)
            col_keys.add(ck)
            cells[(op, ck)] = (r["PAS"] or 0, r["TOT"] or 0)
        ops = sorted(ops)
        cols = sorted(col_keys)
        matrix = []
        for op in ops:
            row = {"operation": op, "cells": []}
            for ck in cols:
                p, t = cells.get((op, ck), (0, 0))
                row["cells"].append({
                    "key": ck, "passed": p, "total": t,
                    "pass_rate": round(100 * p / t, 2) if t else None,
                })
            matrix.append(row)
        return {"group": group, "columns": cols, "matrix": matrix}

    def pareto(self, f: dict, by: str = "operation") -> dict:
        view = self._header_view()
        where, binds = self._analytics_where(f)
        keymap = {"operation": "OPERATIONNAME", "station": "TESTSTATION",
                  "operator": "OPERATORID"}
        col = keymap.get(by, "OPERATIONNAME")
        # Failures only.
        fail_where = where + (" AND " if where else " WHERE ") + "UPPER(TRIM(RESULT)) IN ('FAILED','FAIL')"
        sql = (f"SELECT {col} AS K, COUNT(*) AS FAILURES FROM {view}{fail_where} "
               f"GROUP BY {col} ORDER BY FAILURES DESC")
        _, rows = self._run(sql, dict(binds))
        items, total, cum = [], 0, 0
        total = sum(r["FAILURES"] or 0 for r in rows)
        for r in rows:
            c = r["FAILURES"] or 0
            cum += c
            items.append({
                "key": str(r["K"]) if r["K"] is not None else "(none)",
                "failures": c,
                "cumulative_pct": round(100 * cum / total, 2) if total else 0,
            })
        return {"by": by, "total_failures": total, "items": items}

    def param_yield(self, f: dict, parameter: str) -> dict:
        """% within spec for a parameter. Fetches the relevant measurement rows
        (capped) and reuses the shared spec-verdict logic for exact parity."""
        view = self._meas_view()
        where, binds = self._analytics_where(f, extra_param=parameter)
        cap = getattr(self.cfg, "MAX_ROW_CAP", 5000)
        b = dict(binds)
        b["rowcap"] = cap
        sql = (f"SELECT VALUEMEAN, COMPOPERATOR, SPECMIN, SPECMAX FROM {view}"
               f"{where} FETCH FIRST :rowcap ROWS ONLY")
        _, rows = self._run(sql, b)
        in_spec = out_spec = no_spec = 0
        for r in rows:
            verdict = _within_spec(r)
            if verdict is True:
                in_spec += 1
            elif verdict is False:
                out_spec += 1
            else:
                no_spec += 1
        evaluable = in_spec + out_spec
        return {
            "parameter": parameter, "n": len(rows),
            "in_spec": in_spec, "out_of_spec": out_spec, "no_spec": no_spec,
            "within_spec_pct": round(100 * in_spec / evaluable, 2) if evaluable else None,
        }

    def _latest_measurement_rows(self, f, parameter, cap):
        """Measurements via indexed, bounded batches of test headers.

        Visit recent headers until the requested count or date boundary is reached.
        Each fetch is bounded; the API reports the configured search horizon.
        """
        import time
        deadline = time.monotonic() + max(1, float(f.get("_timeout_secs") or 15))
        header_filters = {key: f.get(key) for key in ("family", "part", "operation", "serial")}
        header_filters["_latest"] = True
        from datetime import timedelta
        from .spec import parse_dt
        floor, window_end = parse_dt(f["date_from"]), parse_dt(f["date_to"])
        window_start = max(floor, window_end - timedelta(days=1))
        batch_size = max(1, min(500, self.cfg.MAX_ROW_CAP))
        columns = ("STARTTIME", "SERIALNUMBER", "VALUEMEAN", "RESULT", "TESTSTATION",
                   "OPERATORID", "UNITS", "SPECMIN", "SPECMAX", "PARTNUMBER",
                   "OPERATIONNAME", "OPERATIONSTEPNAME", "TESTHEADERID", "MEASUREMENTPARAMETERID")
        cursor = None
        rows = []

        def run(sql, binds):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MeasurementWindowTimeout(rows)
            try:
                return self._run(sql, binds, timeout_secs=max(1, int(remaining)))[1]
            except Exception as error:
                if any(code in str(error) for code in ("DPY-4024", "ORA-01013", "DPI-1067")):
                    raise MeasurementWindowTimeout(rows) from error
                raise

        while cap is None or len(rows) < cap:
            header_filters.update(date_from=window_start.isoformat(), date_to=window_end.isoformat())
            header_where, header_binds = self._analytics_where(header_filters)
            page_where = header_where + " AND STARTTIME IS NOT NULL"
            page_binds = dict(header_binds, header_cap=batch_size)
            if cursor:
                page_where += " AND (STARTTIME < :page_time OR (STARTTIME = :page_time AND TESTHEADERID < :page_id))"
                page_binds.update(page_time=cursor[0], page_id=cursor[1])
            headers = run(
                f"SELECT /*+ FIRST_ROWS({batch_size}) */ {', '.join(TABLES['testheader']['columns'])} "
                f"FROM {self._header_view()}{page_where} "
                "ORDER BY STARTTIME DESC, TESTHEADERID DESC FETCH FIRST :header_cap ROWS ONLY",
                page_binds)
            if not headers:
                if window_start <= floor:
                    break
                window_end = window_start - timedelta(seconds=1)
                window_start = max(floor, window_end - timedelta(days=1))
                continue
            # Parent headers already enforce family/product/operation/serial
            # and time bounds. Avoid repeating those joined-view predicates.
            binds = {}
            clauses = ["VALUEMEAN IS NOT NULL"]
            if f.get("parameter_id"):
                clauses.append("PARAMETERID = :chart_parameter_id")
                binds["chart_parameter_id"] = f["parameter_id"]
            else:
                clauses.append("PARAMETERNAME = :chart_parameter")
                binds["chart_parameter"] = parameter
            for key, column in (("operationstep_id", "OPERATIONSTEPID"), ("temperature", "TEMPERATURE")):
                if f.get(key) not in (None, ""):
                    clauses.append(f"{column} = :chart_{key}")
                    binds["chart_" + key] = f[key]
            if not f.get("operationstep_id") and f.get("step"):
                clauses.append("OPERATIONSTEPNAME = :chart_step")
                binds["chart_step"] = f["step"]
            names = []
            for index, header in enumerate(headers):
                name = f"chart_header_{index}"
                names.append(":" + name)
                binds[name] = header["TESTHEADERID"]
            measurement_cursor = None
            while cap is None or len(rows) < cap:
                measurement_binds = dict(binds)
                measurement_limit = min(1000, cap - len(rows)) if cap is not None else 1000
                measurement_binds["remaining"] = measurement_limit
                measurement_where = " AND TESTHEADERID IN (" + ", ".join(names) + ")"
                if measurement_cursor:
                    measurement_where += " AND (STARTTIME < :measurement_time OR (STARTTIME = :measurement_time AND TESTHEADERID < :measurement_header) OR (STARTTIME = :measurement_time AND TESTHEADERID = :measurement_header AND MEASUREMENTPARAMETERID < :measurement_id))"
                    measurement_binds.update(measurement_time=measurement_cursor[0], measurement_header=measurement_cursor[1], measurement_id=measurement_cursor[2])
                batch = run(
                    f"SELECT /*+ FIRST_ROWS(1000) */ {', '.join(columns)} "
                    f"FROM {self._meas_view()} WHERE {' AND '.join(clauses)}{measurement_where} "
                    "ORDER BY STARTTIME DESC, TESTHEADERID DESC, MEASUREMENTPARAMETERID DESC "
                    "FETCH FIRST :remaining ROWS ONLY", measurement_binds)
                rows.extend(batch)
                if len(batch) < measurement_limit:
                    break
                last = batch[-1]
                measurement_cursor = (last["STARTTIME"], last["TESTHEADERID"], last["MEASUREMENTPARAMETERID"])
            cursor = (headers[-1]["STARTTIME"], headers[-1]["TESTHEADERID"])
            if len(headers) < batch_size:
                if window_start <= floor:
                    break
                window_end = window_start - timedelta(seconds=1)
                window_start = max(floor, window_end - timedelta(days=1))
        return rows

    def param_series(self, f: dict, parameter: str, row_cap: int,
                     limit: int = None, fetch_all: bool = False) -> dict:
        import logging, time as _time
        log = logging.getLogger("mtds.oracle")
        view = self._meas_view()
        # Ensure the plot query is always bounded by a date window. If the user
        # didn't pick a range, apply a trend-specific lookback so we never scan
        # the parameter's entire history. This keeps it an index range scan.
        ff = dict(f or {})
        if not ff.get("_latest") and not ff.get("date_from") and not ff.get("date_to"):
            tdays = int(getattr(self.cfg, "TREND_LOOKBACK_DAYS", 30) or 0)
            if tdays > 0:
                ff["_force_lookback_days"] = tdays
        if ff.get("_explorer"):
            # Explorer's point-count choice is independent of grid row caps.
            cap = None if fetch_all else limit
        else:
            default_cap = int(getattr(self.cfg, "TREND_MAX_POINTS", 2000) or row_cap)
            all_cap = int(getattr(self.cfg, "TREND_MAX_POINTS_ALL", 100000) or default_cap)
            if fetch_all:
                cap = all_cap
            elif limit and limit > 0:
                cap = min(limit, all_cap)
            else:
                cap = default_cap
            cap = min(cap, row_cap if row_cap and row_cap > 0 else cap, all_cap)

        # Explorer always uses the paged header/measurement path. Build the
        # legacy direct-query SQL only for callers that actually execute it.
        paged = bool(ff.get("_latest") or ff.get("_explorer"))
        if not paged:
            where, b = self._analytics_where(ff, extra_param=parameter)
            b["rowcap"] = cap
            order_by = "ORDER BY STARTTIME DESC " if getattr(self.cfg, "TREND_ORDER_BY_TIME", True) else ""
            first_rows = f" FIRST_ROWS({cap})" if getattr(self.cfg, "TREND_USE_FIRST_ROWS_HINT", True) else ""
            sql = (f"SELECT /*+ NO_MERGE(series_rows){first_rows} */ * FROM ("
                   "SELECT STARTTIME, SERIALNUMBER, VALUEMEAN, RESULT, TESTSTATION, "
                   "OPERATORID, UNITS, SPECMIN, SPECMAX, PARTNUMBER, OPERATIONNAME, OPERATIONSTEPNAME "
                   f"FROM {view}{where} {order_by}) series_rows FETCH FIRST :rowcap ROWS ONLY")
        # Allow a longer per-statement timeout for the trend plot if configured.
        trend_to = int(getattr(self.cfg, "TREND_QUERY_TIMEOUT_SECS", 0) or 0)
        t0 = _time.time()
        partial = False
        try:
            if paged:
                rows = self._latest_measurement_rows(ff, parameter, cap)
            else:
                _, rows = self._run(sql, b, timeout_secs=(ff.get("_timeout_secs") or trend_to or None))
        except Exception as e:
            log.error("param_series('%s') interrupted after %.2fs: %s", parameter, _time.time() - t0, e)
            is_timeout = any(code in str(e) for code in ("DPY-4024", "ORA-01013", "DPI-1067"))
            if not is_timeout:
                raise
            if isinstance(e, MeasurementWindowTimeout) and e.rows:
                rows = e.rows
                partial = True
            else:
                return {"parameter": parameter, "points": [], "n": 0, "timed_out": True,
                        "spec_min": None, "spec_max": None, "stats": {"n": 0},
                        "error": "Query timed out — narrow the date range or pick a "
                                 "more specific parameter/operation."}
        log.info("param_series('%s'): %d rows in %.2fs", parameter, len(rows),
                 _time.time() - t0)
        pts, specmin, specmax = [], None, None
        ctx_part = ctx_op = ctx_step = None
        for r in rows:
            v = r.get("VALUEMEAN")
            if not isinstance(v, (int, float)):
                continue
            st = r.get("STARTTIME")
            pts.append({
                "t": st.isoformat() if hasattr(st, "isoformat") else (str(st) if st else None),
                "serial": r.get("SERIALNUMBER"),
                "value": v, "result": r.get("RESULT"),
                "station": r.get("TESTSTATION"), "operator": r.get("OPERATORID"),
                "units": r.get("UNITS"),
            })
            if isinstance(r.get("SPECMIN"), (int, float)):
                specmin = r["SPECMIN"]
            if isinstance(r.get("SPECMAX"), (int, float)):
                specmax = r["SPECMAX"]
            # Capture context for the chart title (from the data itself).
            if ctx_part is None and r.get("PARTNUMBER") not in (None, ""):
                ctx_part = r.get("PARTNUMBER")
            if ctx_op is None and r.get("OPERATIONNAME"):
                ctx_op = r.get("OPERATIONNAME")
            if ctx_step is None and r.get("OPERATIONSTEPNAME"):
                ctx_step = r.get("OPERATIONSTEPNAME")
        # We may have fetched newest-first for the index scan; sort ascending so
        # the run chart reads left-to-right in time order.
        pts.sort(key=lambda p: (p["t"] is None, p["t"] or ""))
        values = [p["value"] for p in pts]
        stats = _capability(values, specmin, specmax)
        return {
            "parameter": parameter, "points": pts, "n": len(pts),
            "spec_min": specmin, "spec_max": specmax, "stats": stats,
            "cap": cap, "capped": cap is not None and len(rows) >= cap, "partial": partial,
            "warning": "Query time budget reached; showing the points already retrieved. Narrow the period or choose This serial only for a complete selection." if partial else None,
            "context": {
                "part": ctx_part if ctx_part is not None else (f.get("part") if f else None),
                "operation": ctx_op or (f.get("operation") if f else None),
                "step": ctx_step or (f.get("step") if f else None),
            },
        }

    def genealogy(self, serial: str) -> dict:
        from .genealogy import build_genealogy
        scope, binds = self._family_scope()
        binds["sn"] = serial
        where = " WHERE " + " AND ".join(scope) + " AND SERIALNUMBER = :sn"
        _, rows = self._run(
            "SELECT TESTHEADERID, OPERATIONNAME, TESTSTATION, OPERATORID, RESULT, "
            f"TEMPERATURE, STARTTIME, ENDTIME FROM {self._header_view()}{where} ORDER BY STARTTIME", binds)
        step_view = _qualified(TABLES["testheaderstep"]["view"], self.schema)
        _, steps = self._run(
            "SELECT TESTHEADERSTEPID, TESTHEADERID, SERIALNUMBER, OPERATIONSTEPNAME, "
            f"SEQ, TEMPERATURE, RESULT FROM {step_view}{where} "
            "ORDER BY TESTHEADERID, SEQ, TESTHEADERSTEPID", binds)
        return build_genealogy(serial, rows, steps)

    def full_report(self, serial: str, row_cap: int) -> dict:
        out = {}
        for tk, meta in TABLES.items():
            view = _qualified(meta["view"], self.schema)
            cols = ", ".join(meta["columns"])
            sql = (f"SELECT {cols} FROM {view} WHERE SERIALNUMBER = :sn "
                   f"FETCH FIRST :rowcap ROWS ONLY")
            _, rows = self._run(sql, {"sn": serial, "rowcap": row_cap})
            out[tk] = rows
        return out
