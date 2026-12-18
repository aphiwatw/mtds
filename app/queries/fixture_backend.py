"""Fixture data backend.

Loads the JSON fixtures derived from the real sample exports and answers the
same queries the Oracle backend does, with identical filtering semantics. This
lets the whole UI be demoed with no live database.

Everything here is read-only: fixtures are loaded once and never mutated.
"""
from __future__ import annotations

import datetime
import json
import os
import re
from collections import defaultdict

from ..columns import TABLES, OPERATION_ROUTE
from .spec import (QuerySpec, FilterError, parse_dt, coerce_value, cycle_time_minutes,
                   coerce_int)

_FIXTURE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "fixtures")


def _load(name):
    with open(os.path.join(_FIXTURE_DIR, f"{name}.json")) as f:
        return json.load(f)


class FixtureBackend:
    name = "fixture"

    def __init__(self, cfg=None):
        self.cfg = cfg
        self._data = {k: _load(k) for k in TABLES}
        self._diodes = _load("staging_diode")
        # Small, deterministic fixture rows let the dashboard run without an
        # Oracle connection. Production queries use BINNING.DB_AUTO_BIN_*.
        self._binning_summary = []
        self._binning_header = []
        fixture_events = [
            ("H10-BIN001", 1, "2026-12-01 08:00:00"),
            ("H10-BIN002", 1, "2026-12-01 08:15:00"),
            ("H10-BIN003", 2, "2026-12-01 08:30:00"),
            ("H10-BIN004", 1, "2026-12-01 08:45:00"),
        ]
        fixture_status = {
            "H10-0202-150": ["Pass", "Pass", "Fail", "Pass"],
            "H10-7403-100": ["Pass", "Fail", "Fail", "Pass"],
            "H10-7403-250": ["Fail", "Pass", "Fail", "Pass"],
            "H10-7405-150": ["Fail", "Fail", "Fail", "Fail"],
        }
        self._binning_generic_product_xref = [
            {"PRODUCT_LINE": "H10", "VERSION": 13, "JDE_PRODUCT_ID": "H10-0202-150", "GENERIC_PRODUCT_ID": "22229430-001"},
            {"PRODUCT_LINE": "H10", "VERSION": 13, "JDE_PRODUCT_ID": "H10-7403-100", "GENERIC_PRODUCT_ID": "22229430-001"},
            {"PRODUCT_LINE": "H10", "VERSION": 13, "JDE_PRODUCT_ID": "H10-7403-250", "GENERIC_PRODUCT_ID": "22229430-001"},
            {"PRODUCT_LINE": "H10", "VERSION": 13, "JDE_PRODUCT_ID": "H10-7405-150", "GENERIC_PRODUCT_ID": "22229430"},
        ]
        for event_index, (serial, sequence, stamp) in enumerate(fixture_events):
            self._binning_summary.append({"PRODUCT_LINE": "H10", "VERSION": 13,
                "LOT_NO": serial, "SERIAL_NO": serial, "BIN_SEQ_NO": sequence,
                "BINH_BIN_DATETIME": stamp})
            for product, statuses in fixture_status.items():
                status = statuses[event_index]
                self._binning_header.append({"PRODUCT_LINE": "H10", "VERSION": 13,
                    "LOT_NO": serial, "SERIAL_NO": serial, "JDE_PRODUCT_ID": product,
                    "BINH_BIN_DATETIME": stamp, "BINH_STATUS": status,
                    "BIN_RULE": "Sample binning rule failed" if status == "Fail" else None,
                    "BATCHSEQ": sequence, "BIN_SEQ_NO": sequence})
        # Apply the configured scope once so all fixture query paths agree.
        from ..config import Config
        self.allowed_families = tuple(getattr(cfg, "PRODUCT_FAMILIES", Config.PRODUCT_FAMILIES))
        allowed = set(self.allowed_families)
        self._data = {key: [row for row in rows
                            if row.get("PRODUCTFAMILYNAME") in allowed]
                      for key, rows in self._data.items()}
        # Normalize numeric ids that may have serialized as strings.
        for tk, rows in self._data.items():
            for col in TABLES[tk]["numeric"]:
                for r in rows:
                    if col in r and isinstance(r[col], str):
                        iv = coerce_value(tk, col, r[col])
                        if iv is not None:
                            r[col] = iv

    # -- lifecycle ---------------------------------------------------------
    def healthcheck(self) -> dict:
        return {"backend": "fixture", "ok": True,
                "rows": {k: len(v) for k, v in self._data.items()}}

    # -- low-level filtering ----------------------------------------------
    def _match(self, table_key, row, spec: QuerySpec) -> bool:
        for flt in spec.filters:
            cell = row.get(flt.column)
            want = flt.value
            if flt.op == "like":
                if want is None:
                    continue
                if cell is None or str(want).lower() not in str(cell).lower():
                    return False
                continue
            if flt.op == "in":
                vals = want if isinstance(want, (list, tuple)) else [want]
                cv = coerce_value(table_key, flt.column, cell)
                vlist = [coerce_value(table_key, flt.column, v) for v in vals]
                if cv not in vlist:
                    return False
                continue
            cv = coerce_value(table_key, flt.column, cell)
            wv = coerce_value(table_key, flt.column, want)
            if cv is None or wv is None:
                # null comparisons (other than eq-null) never match
                if flt.op == "eq" and cv == wv:
                    continue
                return False
            if flt.op == "eq" and not cv == wv:
                return False
            if flt.op == "ne" and not cv != wv:
                return False
            if flt.op == "gte" and not cv >= wv:
                return False
            if flt.op == "lte" and not cv <= wv:
                return False
            if flt.op == "gt" and not cv > wv:
                return False
            if flt.op == "lt" and not cv < wv:
                return False
        # date range
        if spec.date_column and (spec.date_from or spec.date_to):
            dv = parse_dt(row.get(spec.date_column))
            if dv is None:
                return False
            if spec.date_from:
                fr = parse_dt(spec.date_from)
                if fr and dv < fr:
                    return False
            if spec.date_to:
                to = parse_dt(spec.date_to)
                if to and dv > to:
                    return False
        return True

    def query(self, spec: QuerySpec, row_cap: int) -> dict:
        rows = self._data[spec.table_key]
        matched = [r for r in rows if self._match(spec.table_key, r, spec)]
        total = len(matched)
        capped = total > row_cap

        if spec.sort_by:
            def sortkey(r):
                v = coerce_value(spec.table_key, spec.sort_by, r.get(spec.sort_by))
                return (v is not None, v if v is not None else "") if spec.sort_dir == "desc" else (v is None, v if v is not None else "")
            matched.sort(key=sortkey, reverse=(spec.sort_dir == "desc"))

        matched = matched[:row_cap]
        start = (spec.page - 1) * spec.page_size
        page_rows = matched[start:start + spec.page_size]
        cols = spec.columns or TABLES[spec.table_key]["columns"]
        page_rows = [{c: r.get(c) for c in cols} for r in page_rows]
        return {
            "rows": page_rows,
            "columns": cols,
            "total": total,
            "page": spec.page,
            "page_size": spec.page_size,
            "row_cap": row_cap,
            "capped": capped,
        }

    def query_all(self, spec: QuerySpec, row_cap: int) -> list[dict]:
        """All matching rows (capped), used for export. No pagination."""
        rows = self._data[spec.table_key]
        matched = [r for r in rows if self._match(spec.table_key, r, spec)]
        if spec.sort_by:
            def sortkey(row):
                value = coerce_value(spec.table_key, spec.sort_by, row.get(spec.sort_by))
                tie = coerce_int(row.get("TESTHEADERID"), 0) if spec.table_key == "testheader" and spec.sort_by == "STARTTIME" else 0
                return (value, tie)
            # Sort the whole match set before limiting, with missing values last.
            present = [row for row in matched if coerce_value(spec.table_key, spec.sort_by, row.get(spec.sort_by)) is not None]
            absent = [row for row in matched if coerce_value(spec.table_key, spec.sort_by, row.get(spec.sort_by)) is None]
            matched = sorted(present, key=sortkey, reverse=(spec.sort_dir == "desc")) + absent
        matched = matched[:row_cap]
        cols = spec.columns or TABLES[spec.table_key]["columns"]
        return [{c: r.get(c) for c in cols} for r in matched]

    def iter_export_rows(self, spec, batch_size=1000):
        """Fixture exports include every matching source row."""
        yield from self.query_all(spec, len(self._data[spec.table_key]))

    def latest_serials(self, spec, limit):
        """Latest matching run per serial, deduplicated before the row limit."""
        rows = self.query_all(spec, len(self._data["testheader"]))
        seen, latest = set(), []
        for row in rows:
            serial = row.get("SERIALNUMBER")
            if serial in (None, "") or serial in seen:
                continue
            seen.add(serial)
            latest.append(row)
            if len(latest) >= limit:
                break
        return latest

    # -- lookups (cached lists) -------------------------------------------
    def lookups(self) -> dict:
        th = self._data["testheader"]
        families = sorted({str(r["PRODUCTFAMILYNAME"]) for r in th if r.get("PRODUCTFAMILYNAME")})
        parts = sorted({coerce_int(r["PARTNUMBER"]) for r in th
                        if r.get("PARTNUMBER") is not None and coerce_int(r["PARTNUMBER"]) is not None})
        ops = sorted({str(r["OPERATIONNAME"]) for r in th if r.get("OPERATIONNAME")})
        stations = sorted({str(r["TESTSTATION"]) for r in th if r.get("TESTSTATION") not in (None, "")})
        operators = sorted({str(r["OPERATORID"]) for r in th if r.get("OPERATORID") not in (None, "")})
        # Steps live on the step fact table in fixture mode (no separate ref).
        steps = sorted({str(r["OPERATIONSTEPNAME"]) for r in self._data.get("testheaderstep", [])
                        if r.get("OPERATIONSTEPNAME")})
        # Parameters list is large and expensive on Oracle; mirror that on the
        # fixture by deferring it from the base lookups payload (it's only
        # needed on the Trend page, which loads it lazily via the dependent
        # lookups endpoint).
        defer = bool(getattr(self, "cfg", None) and
                     getattr(self.cfg, "LOOKUPS_DEFER_PARAMETERS", True))
        if defer:
            params = []
        else:
            params = sorted({str(r["PARAMETERNAME"]) for r in self._data["measurement"]
                             if r.get("PARAMETERNAME")})[:2000]
        return {
            "families": list(self.allowed_families), "parts": parts, "operations": ops,
            "steps": steps, "stations": stations, "operators": operators,
            "parameters": params, "route": OPERATION_ROUTE,
        }

    def dependent_lookups(self, selected: dict) -> dict:
        """Cascading-filter options with the SAME relational model the Oracle
        backend uses (via its reference catalog views), so a selection that has
        data never yields an empty/mismatched parameter list. Linkages:

          family    ↔ part        (co-occur on the same fact rows)
          operation ↔ step        (OPERATIONSTEP relation)
          operation → parameter   (PARAMETER relation)
          step      → parameter   (PARAMETER relation)

        IMPORTANT: the dropdown values are now ALL sourced from the
        *measurement* fact table — the same table the parameter list comes
        from — rather than from *testheader*. Previously the four dropdowns
        were built from testheader while the parameter list was built from
        measurement, and the two tables disagree on which operations/stations
        exist (e.g. testheader has PHOTO_VI/Rx_FA_AA/Tx_FA_AA with no
        measurement rows, while measurement has EEPROM_TEST/TC_BER_TEST that
        never appeared in the dropdowns). Sourcing everything from one table
        removes that mismatch.

        A column is NOT constrained by its own current selection, so changing
        one dropdown still shows that column's full set of valid options.
        Family/part do NOT narrow operations/steps/parameters and vice-versa,
        mirroring the Oracle reference tables (which have no family↔operation
        link). Returns the same keys as lookups() (minus parameters).
        """
        sel = selected or {}
        meas = self._data["measurement"]

        def _norm_op(v):
            return str(v) if v not in (None, "") else None

        # ---- family ↔ part (co-occurrence on fact rows) -------------------
        # families narrowed by the selected part only; parts narrowed by the
        # selected family only.
        families = sorted({
            str(r["PRODUCTFAMILYNAME"]) for r in meas
            if r.get("PRODUCTFAMILYNAME")
            and (sel.get("part") in (None, "", "all")
                 or coerce_int(r.get("PARTNUMBER")) == coerce_int(sel["part"]))
        })
        parts = sorted({
            coerce_int(r["PARTNUMBER"]) for r in meas
            if r.get("PARTNUMBER") is not None
            and coerce_int(r["PARTNUMBER"]) is not None
            and (not sel.get("family")
                 or str(r.get("PRODUCTFAMILYNAME")) == str(sel["family"]))
        })

        # ---- operation ↔ step (mutually consistent) -----------------------
        # operations narrowed by the selected step only; steps narrowed by the
        # selected operation only. Both come from the measurement table so the
        # operation/step values always have backing parameter data.
        ops = sorted({
            _norm_op(r["OPERATIONNAME"]) for r in meas
            if r.get("OPERATIONNAME")
            and (not sel.get("step")
                 or str(r.get("OPERATIONSTEPNAME")) == str(sel["step"]))
        })
        steps = sorted({
            str(r["OPERATIONSTEPNAME"]) for r in meas
            if r.get("OPERATIONSTEPNAME")
            and (not sel.get("operation")
                 or str(r.get("OPERATIONNAME")) == str(sel["operation"]))
        })

        # ---- stations / operators -----------------------------------------
        # No reference link in the canonical model; show the full set that has
        # measurement data (not constrained by operation, mirroring Oracle's
        # testheader-sourced, lookback-bounded list — but kept consistent with
        # the parameter source table here).
        stations = sorted({
            str(r["TESTSTATION"]) for r in meas
            if r.get("TESTSTATION") not in (None, "")
        })
        operators = sorted({
            str(r["OPERATORID"]) for r in meas
            if r.get("OPERATORID") not in (None, "")
        })

        return {
            "families": list(self.allowed_families), "parts": parts, "operations": ops,
            "steps": steps, "stations": stations, "operators": operators,
            "route": OPERATION_ROUTE,
        }

    def dependent_parameters(self, selected: dict) -> dict:
        """Distinct PARAMETERNAME narrowed by the UPSTREAM filters in hierarchy
        order: productfamily > product(part) > operation > operationstep >
        PARAMETER. Station/operator sit DOWNSTREAM of parameter, so they do not
        narrow it. Sourced from the measurement table (the single source of
        truth for the parameter ↔ family/part/operation/step relation).
        """
        sel = selected or {}
        names = set()
        want_fam = str(sel["family"]) if sel.get("family") else None
        want_part = coerce_int(sel["part"]) if sel.get("part") not in (None, "", "all") else None
        want_op = str(sel["operation"]) if sel.get("operation") else None
        want_step = str(sel["step"]) if sel.get("step") else None
        for r in self._data["measurement"]:
            if not r.get("PARAMETERNAME"):
                continue
            if want_fam and str(r.get("PRODUCTFAMILYNAME")) != want_fam:
                continue
            if want_part is not None and coerce_int(r.get("PARTNUMBER")) != want_part:
                continue
            if want_op and str(r.get("OPERATIONNAME")) != want_op:
                continue
            if want_step and str(r.get("OPERATIONSTEPNAME")) != want_step:
                continue
            names.add(str(r["PARAMETERNAME"]))
        return {"parameters": sorted(names)}

    # -- analytics helpers -------------------------------------------------
    def _filtered_headers(self, f: dict):
        rows = self._data["testheader"]
        out = []
        df = parse_dt(f.get("date_from"))
        dt = parse_dt(f.get("date_to"))
        for r in rows:
            if f.get("family") and r.get("PRODUCTFAMILYNAME") != f["family"]:
                continue
            if f.get("part") not in (None, "", "all"):
                if coerce_int(r.get("PARTNUMBER")) != coerce_int(f["part"]):
                    continue
            if f.get("operation") and r.get("OPERATIONNAME") != f["operation"]:
                continue
            if f.get("station") and r.get("TESTSTATION") != f["station"]:
                continue
            if f.get("operator") and r.get("OPERATORID") != f["operator"]:
                continue
            st = parse_dt(r.get("STARTTIME"))
            if df and (st is None or st < df):
                continue
            if dt and (st is None or st > dt):
                continue
            out.append(r)
        return out

    def dashboard(self, f: dict) -> dict:
        rows = self._filtered_headers(f)
        total_runs = len(rows)
        passed = sum(1 for r in rows if str(r.get("RESULT", "")).strip().upper() in {"PASSED", "PASS", "DONE"})
        serials = {r["SERIALNUMBER"] for r in rows}
        # pass rate by operation
        by_op_tot, by_op_pass = defaultdict(int), defaultdict(int)
        cyc_by_op = defaultdict(list)
        for r in rows:
            op = r.get("OPERATIONNAME")
            by_op_tot[op] += 1
            if str(r.get("RESULT", "")).strip().upper() in {"PASSED", "PASS", "DONE"}:
                by_op_pass[op] += 1
            ct = cycle_time_minutes(r.get("STARTTIME"), r.get("ENDTIME"), precision=6)
            if ct is not None:
                cyc_by_op[op].append(ct)
        op_rows = []
        for op in sorted(by_op_tot, key=lambda o: by_op_tot[o], reverse=True):
            tot = by_op_tot[op]
            ps = by_op_pass[op]
            cyc = sorted(cyc_by_op[op])
            median = cyc[len(cyc) // 2] if cyc else None
            op_rows.append({
                "operation": op, "total": tot, "passed": ps,
                "failed": tot - ps,
                "pass_rate": round(100 * ps / tot, 2) if tot else None,
                "median_cycle_min": median,
            })
        # daily volume + yield
        by_day_tot, by_day_pass = defaultdict(int), defaultdict(int)
        for r in rows:
            st = parse_dt(r.get("STARTTIME"))
            if not st:
                continue
            day = st.date().isoformat()
            by_day_tot[day] += 1
            if str(r.get("RESULT", "")).strip().upper() in {"PASSED", "PASS", "DONE"}:
                by_day_pass[day] += 1
        daily = [{
            "day": d, "runs": by_day_tot[d],
            "yield": round(100 * by_day_pass[d] / by_day_tot[d], 2) if by_day_tot[d] else None,
        } for d in sorted(by_day_tot)]
        # top failing stations
        st_tot, st_fail = defaultdict(int), defaultdict(int)
        for r in rows:
            s = r.get("TESTSTATION")
            st_tot[s] += 1
            if str(r.get("RESULT", "")).strip().upper() in {"FAILED", "FAIL"}:
                st_fail[s] += 1
        top_fail_stations = sorted(
            ({"station": str(s) if s is not None else "(none)",
              "failed": st_fail[s], "total": st_tot[s],
              "fail_rate": round(100 * st_fail[s] / st_tot[s], 2) if st_tot[s] else 0}
             for s in st_tot if st_fail[s] > 0),
            key=lambda x: x["failed"], reverse=True)[:10]
        # first-pass yield: a serial+operation passes on its first attempt
        fpy = self._first_pass_yield(rows)
        return {
            "kpis": {
                "units_tested": len(serials),
                "total_runs": total_runs,
                "distinct_serials": len(serials),
                "overall_pass_rate": round(100 * passed / total_runs, 2) if total_runs else None,
                "first_pass_yield": fpy["overall"],
            },
            "by_operation": op_rows,
            "daily": daily,
            "top_failing_operations": sorted(
                [o for o in op_rows if o["failed"] > 0],
                key=lambda x: x["failed"], reverse=True)[:10],
            "top_failing_stations": top_fail_stations,
            "first_pass_yield_by_op": fpy["by_op"],
        }

    def _first_pass_yield(self, rows):
        # group attempts by (serial, operation) ordered by start time
        attempts = defaultdict(list)
        for r in rows:
            key = (r.get("SERIALNUMBER"), r.get("OPERATIONNAME"))
            attempts[key].append(r)
        by_op_first_tot, by_op_first_pass = defaultdict(int), defaultdict(int)
        by_op_final_pass = defaultdict(int)
        for (sn, op), runs in attempts.items():
            runs_sorted = sorted(runs, key=lambda r: parse_dt(r.get("STARTTIME")) or datetime.datetime.min)
            first = runs_sorted[0]
            by_op_first_tot[op] += 1
            if str(first.get("RESULT", "")).strip().upper() in {"PASSED", "PASS", "DONE"}:
                by_op_first_pass[op] += 1
            if any(str(r.get("RESULT", "")).strip().upper() in {"PASSED", "PASS", "DONE"} for r in runs_sorted):
                by_op_final_pass[op] += 1
        by_op = []
        tot_first = tot_pass = 0
        for op in sorted(by_op_first_tot):
            t = by_op_first_tot[op]
            p = by_op_first_pass[op]
            fp = by_op_final_pass[op]
            tot_first += t
            tot_pass += p
            by_op.append({
                "operation": op, "units": t,
                "first_pass": round(100 * p / t, 2) if t else None,
                "final_yield": round(100 * fp / t, 2) if t else None,
            })
        return {
            "overall": round(100 * tot_pass / tot_first, 2) if tot_first else None,
            "by_op": by_op,
        }

    def yield_matrix(self, f: dict, group: str = "day") -> dict:
        """Rows = OPERATIONNAME, columns = day or station; cells = pass %."""
        rows = self._filtered_headers(f)
        cells = defaultdict(lambda: [0, 0])  # (op, col) -> [passed, total]
        col_keys = set()
        for r in rows:
            op = r.get("OPERATIONNAME")
            if group == "station":
                ck = r.get("TESTSTATION")
            else:
                st = parse_dt(r.get("STARTTIME"))
                ck = st.date().isoformat() if st else "unknown"
            col_keys.add(str(ck) if ck is not None else "(none)")
            cell = cells[(op, str(ck) if ck is not None else "(none)")]
            cell[1] += 1
            if str(r.get("RESULT", "")).strip().upper() in {"PASSED", "PASS", "DONE"}:
                cell[0] += 1
        ops = sorted({op for (op, _) in cells})
        cols = sorted(col_keys)
        matrix = []
        for op in ops:
            row = {"operation": op, "cells": []}
            for ck in cols:
                p, t = cells.get((op, ck), [0, 0])
                row["cells"].append({
                    "key": ck, "passed": p, "total": t,
                    "pass_rate": round(100 * p / t, 2) if t else None,
                })
            matrix.append(row)
        return {"group": group, "columns": cols, "matrix": matrix}

    def pareto(self, f: dict, by: str = "operation") -> dict:
        rows = self._filtered_headers(f)
        counts = defaultdict(int)
        keymap = {"operation": "OPERATIONNAME", "station": "TESTSTATION",
                  "operator": "OPERATORID"}
        col = keymap.get(by, "OPERATIONNAME")
        for r in rows:
            if str(r.get("RESULT", "")).strip().upper() in {"FAILED", "FAIL"}:
                k = r.get(col)
                counts[str(k) if k is not None else "(none)"] += 1
        items = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
        total = sum(c for _, c in items)
        out, cum = [], 0
        for k, c in items:
            cum += c
            out.append({"key": k, "failures": c,
                        "cumulative_pct": round(100 * cum / total, 2) if total else 0})
        return {"by": by, "total_failures": total, "items": out}

    def param_yield(self, f: dict, parameter: str) -> dict:
        """% within spec for a chosen PARAMETERNAME, honoring COMPOPERATOR."""
        rows = self._data["measurement"]
        sel = []
        df = parse_dt(f.get("date_from"))
        dt = parse_dt(f.get("date_to"))
        for r in rows:
            if r.get("PARAMETERNAME") != parameter:
                continue
            if f.get("family") and r.get("PRODUCTFAMILYNAME") != f["family"]:
                continue
            if f.get("operation") and r.get("OPERATIONNAME") != f["operation"]:
                continue
            if f.get("step") and r.get("OPERATIONSTEPNAME") != f["step"]:
                continue
            if f.get("station") and r.get("TESTSTATION") != f["station"]:
                continue
            st = parse_dt(r.get("STARTTIME"))
            if df and (st is None or st < df):
                continue
            if dt and (st is None or st > dt):
                continue
            sel.append(r)
        in_spec = out_spec = no_spec = 0
        for r in sel:
            verdict = _within_spec(r)
            if verdict is True:
                in_spec += 1
            elif verdict is False:
                out_spec += 1
            else:
                no_spec += 1
        evaluable = in_spec + out_spec
        return {
            "parameter": parameter, "n": len(sel),
            "in_spec": in_spec, "out_of_spec": out_spec, "no_spec": no_spec,
            "within_spec_pct": round(100 * in_spec / evaluable, 2) if evaluable else None,
        }

    def param_series(self, f: dict, parameter: str, row_cap: int,
                     limit: int = None, fetch_all: bool = False) -> dict:
        rows = self._data["measurement"]
        df = parse_dt(f.get("date_from"))
        dt = parse_dt(f.get("date_to"))
        pts = []
        specmin = specmax = None
        ctx_part = ctx_op = ctx_step = None
        for r in rows:
            if f.get("serial") and r.get("SERIALNUMBER") != f["serial"]:
                continue
            if f.get("parameter_id") and str(r.get("PARAMETERID")) != str(f["parameter_id"]):
                continue
            if f.get("operationstep_id") and str(r.get("OPERATIONSTEPID")) != str(f["operationstep_id"]):
                continue
            if f.get("temperature") is not None and str(r.get("TEMPERATURE")) != str(f["temperature"]):
                continue
            if r.get("PARAMETERNAME") != parameter:
                continue
            if f.get("family") and r.get("PRODUCTFAMILYNAME") != f["family"]:
                continue
            if f.get("part") not in (None, "", "all"):
                if coerce_int(r.get("PARTNUMBER")) != coerce_int(f["part"]):
                    continue
            if f.get("operation") and r.get("OPERATIONNAME") != f["operation"]:
                continue
            if f.get("step") and r.get("OPERATIONSTEPNAME") != f["step"]:
                continue
            if f.get("station") and r.get("TESTSTATION") != f["station"]:
                continue
            st = parse_dt(r.get("STARTTIME"))
            if df and (st is None or st < df):
                continue
            if dt and (st is None or st > dt):
                continue
            v = r.get("VALUEMEAN")
            if not isinstance(v, (int, float)):
                continue
            pts.append({
                "t": (st.isoformat() if st else None),
                "serial": r.get("SERIALNUMBER"),
                "value": v, "result": r.get("RESULT"),
                "station": r.get("TESTSTATION"), "operator": r.get("OPERATORID"),
                "units": r.get("UNITS"),
            })
            if isinstance(r.get("SPECMIN"), (int, float)):
                specmin = r["SPECMIN"]
            if isinstance(r.get("SPECMAX"), (int, float)):
                specmax = r["SPECMAX"]
            if ctx_part is None and r.get("PARTNUMBER") not in (None, ""):
                ctx_part = r.get("PARTNUMBER")
            if ctx_op is None and r.get("OPERATIONNAME"):
                ctx_op = r.get("OPERATIONNAME")
            if ctx_step is None and r.get("OPERATIONSTEPNAME"):
                ctx_step = r.get("OPERATIONSTEPNAME")
        # Determine the effective cap (mirrors the Oracle backend).
        default_cap = int(getattr(self.cfg, "TREND_MAX_POINTS", 2000)) if hasattr(self, "cfg") else 2000
        all_cap = int(getattr(self.cfg, "TREND_MAX_POINTS_ALL", 100000)) if hasattr(self, "cfg") else 100000
        if fetch_all:
            cap = all_cap
        elif limit and limit > 0:
            cap = min(limit, all_cap)
        else:
            cap = default_cap
        if row_cap and row_cap > 0:
            cap = min(cap, row_cap, all_cap)
        if f.get("_explorer"):
            cap = None if fetch_all else limit
        # Keep the MOST RECENT cap points (matches the Oracle backend, which
        # fetches newest-first), then present ascending for the run chart.
        pts.sort(key=lambda p: (p["t"] is None, p["t"] or ""))
        capped = cap is not None and len(pts) > cap
        if capped:
            pts = pts[-cap:]
        values = [p["value"] for p in pts]
        stats = _capability(values, specmin, specmax)
        return {
            "parameter": parameter, "points": pts, "n": len(pts),
            "spec_min": specmin, "spec_max": specmax,
            "stats": stats, "cap": cap, "capped": capped,
            "context": {
                "part": ctx_part if ctx_part is not None else f.get("part"),
                "operation": ctx_op or f.get("operation"),
                "step": ctx_step or f.get("step"),
            },
        }

    # -- traceability ------------------------------------------------------
    def genealogy(self, serial: str) -> dict:
        from .genealogy import build_genealogy
        rows = [r for r in self._data["testheader"] if r.get("SERIALNUMBER") == serial]
        rows.sort(key=lambda r: parse_dt(r.get("STARTTIME")) or datetime.datetime.min)
        steps = [r for r in self._data["testheaderstep"] if r.get("SERIALNUMBER") == serial]
        return build_genealogy(serial, rows, steps)

    def full_report(self, serial: str, row_cap: int) -> dict:
        out = {}
        for tk in TABLES:
            rows = [r for r in self._data[tk] if r.get("SERIALNUMBER") == serial]
            out[tk] = rows[:row_cap]
        return out

    def module_components(self, serial, limit, chip=None):
        from ..columns import DIODE_COLUMNS, DIODE_LINK_COLUMNS
        columns = DIODE_COLUMNS if chip is not None else DIODE_LINK_COLUMNS
        matches = [r for r in self._diodes if r.get("LOT_NO") == serial
                   and (chip is None or r.get("SERIAL_NUMBER") == chip)]
        matches.sort(key=lambda r: (str(r.get("SHIP_DATE") or ""), str(r.get("SERIAL_NUMBER") or "")), reverse=True)
        rows, seen = [], set()
        for r in matches:
            values = tuple(r.get(col) for col in columns)
            if values in seen:
                continue
            seen.add(values)
            rows.append(dict(zip(columns, values)))
            if len(rows) >= limit:
                break
        return rows

    def header_misc(self, header_id, limit):
        from .spec import Filter
        spec = QuerySpec(table_key="testheadermisc", filters=[Filter("TESTHEADERID", "eq", header_id)],
                         sort_by="TESTHEADERMISCID")
        rows, seen = [], set()
        for row in self.query_all(spec, len(self._data["testheadermisc"])):
            values = tuple(row.get(col) for col in TABLES["testheadermisc"]["columns"])
            if values in seen:
                continue
            seen.add(values)
            rows.append(row)
            if len(rows) >= limit:
                break
        return rows

    # -- automatic binning ------------------------------------------------
    def _binning_matches(self, row, filters):
        if row.get("PRODUCT_LINE") not in self.allowed_families:
            return False
        if filters.get("family") and row.get("PRODUCT_LINE") != filters["family"]:
            return False
        stamp = parse_dt(row.get("BINH_BIN_DATETIME"))
        if not stamp or not (filters["date_from"] <= stamp.date().isoformat() <= filters["date_to"]):
            return False
        serials = filters.get("serials") or []
        return not serials or str(row.get("SERIAL_NO") or "").strip().upper() in serials

    def _binning_status_matches(self, row, status):
        if status not in ("PASS", "FAIL"):
            return True
        value = str(row.get("BINH_STATUS") or "").strip().upper()
        return value in (("PASS", "P") if status == "PASS" else ("FAIL", "F"))

    @staticmethod
    def _binning_missing_generic_rule(row):
        rule = str(row.get("RULE_DESC") or row.get("BIN_RULE") or "")
        normalized = " ".join(rule.upper().split())
        return "GENERIC PRODUCT:" in normalized and "NOT EXISTS" in normalized

    @staticmethod
    def _binning_sequence_number(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return float("-inf")

    def binning_dashboard(self, filters):
        events = [row for row in self._binning_summary if self._binning_matches(row, filters)]
        header = [row for row in self._binning_header if self._binning_matches(row, filters)]
        by_event = defaultdict(list)
        for row in header:
            key = (row.get("PRODUCT_LINE"), row.get("VERSION"), row.get("SERIAL_NO"),
                   row.get("BIN_SEQ_NO"), row.get("BINH_BIN_DATETIME"))
            by_event[key].append(row)
        by_day = defaultdict(set)
        by_serial = defaultdict(set)
        for event in events:
            key = (event.get("PRODUCT_LINE"), event.get("VERSION"), event.get("SERIAL_NO"),
                   event.get("BIN_SEQ_NO"), event.get("BINH_BIN_DATETIME"))
            matches = by_event.get(key, [])
            statuses = {str(row.get("BINH_STATUS") or "").strip().upper() for row in matches}
            day = parse_dt(event.get("BINH_BIN_DATETIME")).date().isoformat()
            serial_key = (event.get("PRODUCT_LINE"), event.get("SERIAL_NO"))
            by_day[(day, *serial_key)].update(statuses)
            by_serial[serial_key].update(statuses)

        daily = []
        daily_statuses = defaultdict(list)
        for (day, _family, _serial), statuses in by_day.items():
            daily_statuses[day].append(statuses)
        for day, groups in sorted(daily_statuses.items()):
            passed = sum(bool(statuses & {"PASS", "P"}) for statuses in groups)
            completed = sum(bool(statuses & {"PASS", "P", "FAIL", "F"}) for statuses in groups)
            daily.append({"day": day, "serials": len(groups), "passed_serials": passed,
                          "completed_serials": completed,
                          "unresolved_serials": len(groups) - completed,
                          "yield": round(100 * passed / completed, 1) if completed else None})
        passed = sum(bool(statuses & {"PASS", "P"}) for statuses in by_serial.values())
        completed = sum(bool(statuses & {"PASS", "P", "FAIL", "F"}) for statuses in by_serial.values())
        totals = {"serials": len(by_serial), "passed_serials": passed,
                  "completed_serials": completed, "unresolved_serials": len(by_serial) - completed}
        totals["yield"] = round(100 * passed / completed, 1) if completed else None

        current_versions = {}
        for row in self._binning_generic_product_xref:
            line, version = row["PRODUCT_LINE"], row["VERSION"]
            current_versions[line] = max(current_versions.get(line, version), version)
        current_xref = {(row["PRODUCT_LINE"], row["JDE_PRODUCT_ID"]): (row["VERSION"], row["GENERIC_PRODUCT_ID"])
                        for row in self._binning_generic_product_xref
                        if row["VERSION"] == current_versions.get(row["PRODUCT_LINE"])}
        latest_sequences = {}
        for row in header:
            xref_mapping = current_xref.get((row.get("PRODUCT_LINE"), row.get("JDE_PRODUCT_ID")))
            if xref_mapping is None or row.get("VERSION") != xref_mapping[0]:
                continue
            key = (row.get("PRODUCT_LINE"), row.get("VERSION"), row.get("SERIAL_NO"))
            latest_sequences[key] = max(latest_sequences.get(key, float("-inf")),
                                        self._binning_sequence_number(row.get("BIN_SEQ_NO")))

        product_statuses = defaultdict(set)
        selected_jdes = set()
        for row in header:
            status = str(row.get("BINH_STATUS") or "").strip().upper()
            xref_key = (row.get("PRODUCT_LINE"), row.get("JDE_PRODUCT_ID"))
            xref_mapping = current_xref.get(xref_key)
            if xref_mapping is None or row.get("VERSION") != xref_mapping[0]:
                continue
            sequence_key = (row.get("PRODUCT_LINE"), row.get("VERSION"), row.get("SERIAL_NO"))
            if self._binning_sequence_number(row.get("BIN_SEQ_NO")) != latest_sequences.get(sequence_key):
                continue
            if self._binning_missing_generic_rule(row):
                continue
            xref_version, generic_product = xref_mapping
            selected_jdes.add((row.get("PRODUCT_LINE"), xref_version, row.get("JDE_PRODUCT_ID"), generic_product))
            key = (row.get("PRODUCT_LINE"), xref_version, row.get("SERIAL_NO"),
                   row.get("JDE_PRODUCT_ID"), generic_product)
            product_statuses[key].add(status)
        generic_serials = defaultdict(set)
        jde_counts = defaultdict(lambda: {"pass_count": 0, "fail_count": 0, "incomplete_count": 0})
        for (_family, version, serial, jde_product, product), statuses in product_statuses.items():
            generic_serials[(_family, version, product)].add(serial)
            counts = jde_counts[(_family, version, jde_product, product)]
            if statuses & {"PASS", "P"}:
                counts["pass_count"] += 1
            elif statuses & {"FAIL", "F"}:
                counts["fail_count"] += 1
            elif statuses & {"INCOMPLETE DATA", "INCOMPLETE", "D"}:
                counts["incomplete_count"] += 1
        products = []
        for family, version, jde_product, generic_product in sorted(
                selected_jdes, key=lambda item: (str(item[2] or ""), str(item[3] or ""))):
            counts = jde_counts[(family, version, jde_product, generic_product)]
            total = len(generic_serials[(family, version, generic_product)])
            products.append({"jde_product_id": jde_product, "generic_product_id": generic_product,
                "current_version": version,
                "total_count": total,
                "pass_count": counts["pass_count"], "fail_count": counts["fail_count"],
                "incomplete_count": counts["incomplete_count"],
                "pass_rate": round(100 * counts["pass_count"] / total, 1) if total else None})
        return {"summary": totals, "daily": daily, "products": products}

    def _fixture_binning_parameter_rows(self, filters):
        from datetime import timedelta
        generic_by_jde = {
            (row["PRODUCT_LINE"], row["VERSION"], row["JDE_PRODUCT_ID"]): row["GENERIC_PRODUCT_ID"]
            for row in self._binning_generic_product_xref
        }
        parameters = (
            ("IMAX1_0", "mA", None, 610.0, 395.0),
            ("CWL_MIN1_0", "nm", 970.0, None, 974.0),
            ("CWL_MAX1_0", "nm", None, 980.0, 976.0),
        )
        output = []
        for index, event in enumerate(self._binning_header):
            if event.get("PRODUCT_LINE") != filters["family"]:
                continue
            version = event.get("VERSION")
            generic = generic_by_jde.get((event.get("PRODUCT_LINE"), version, event.get("JDE_PRODUCT_ID")))
            if generic is None or self._binning_missing_generic_rule(event):
                continue
            stamp = parse_dt(event.get("BINH_BIN_DATETIME"))
            if not stamp or not (filters["date_from"] <= stamp.date().isoformat() <= filters["date_to"]):
                continue
            if filters.get("serials") and str(event.get("SERIAL_NO") or "").upper() not in filters["serials"]:
                continue
            if filters.get("jde_product_id") and event.get("JDE_PRODUCT_ID") != filters["jde_product_id"]:
                continue
            if filters.get("generic_product_id") and str(generic) != filters["generic_product_id"]:
                continue
            for p_index, (parameter, units, lsl, usl, center) in enumerate(parameters):
                serial_num = int(re.sub(r"\D", "", str(event.get("SERIAL_NO") or ""))[-3:] or index + 1)
                value = center + ((serial_num * (p_index + 3) + index) % 17 - 8) * (0.4 if p_index else 1.2)
                parameter_result = ("LOG" if lsl is None and usl is None else
                    "FAIL" if (lsl is not None and value < lsl) or (usl is not None and value > usl) else "PASS")
                if filters.get("status") in {"PASS", "FAIL"} and filters["status"] != parameter_result:
                    continue
                output.append({
                    "id": f"{event.get('SERIAL_NO')}:{event.get('JDE_PRODUCT_ID')}:{parameter}",
                    "product_line": event.get("PRODUCT_LINE"), "version": event.get("VERSION"),
                    "serial": event.get("SERIAL_NO"), "jde_product_id": event.get("JDE_PRODUCT_ID"),
                    "bin_seq_no": event.get("BIN_SEQ_NO"), "bin_time": stamp,
                    "generic_product_id": generic, "parameter": parameter, "value": value,
                    "psm_version": 13, "created": stamp - timedelta(seconds=75),
                    "status": parameter_result, "lsl": lsl, "usl": usl, "units": units,
                })
        if filters.get("psm_version") != "ALL":
            output = [row for row in output if row["psm_version"] == filters["psm_version"]]
        return output

    @staticmethod
    def _capability_values(values, lsl, usl):
        if not values:
            return {"mean": None, "cpk": None, "ppk": None}
        mean = sum(values) / len(values)
        sigma = (sum((value - mean) ** 2 for value in values) / (len(values) - 1)) ** 0.5 if len(values) > 1 else None
        mr_sigma = (sum(abs(values[i] - values[i - 1]) for i in range(1, len(values))) / (len(values) - 1) / 1.128) if len(values) > 1 else None
        def index_for(spread):
            if spread is None or spread <= 0:
                return None
            sides = []
            if usl is not None:
                sides.append((usl - mean) / (3 * spread))
            if lsl is not None:
                sides.append((mean - lsl) / (3 * spread))
            return min(sides) if sides else None
        return {"mean": mean, "cpk": index_for(mr_sigma), "ppk": index_for(sigma)}

    def binning_parameter_summary(self, filters):
        records = self._fixture_binning_parameter_rows(filters)
        grouped = defaultdict(list)
        for record in records:
            grouped[(record["parameter"], record["jde_product_id"], record["generic_product_id"], record["psm_version"])].append(record)
        rows = []
        for (parameter, jde, generic, psm), items in sorted(grouped.items()):
            items.sort(key=lambda row: row["created"])
            values = [row["value"] for row in items]
            lsl, usl = items[0]["lsl"], items[0]["usl"]
            capabilities = self._capability_values(values, lsl, usl)
            rows.append({"parameter": parameter, "jde_product_id": jde, "generic_product_id": generic,
                         "psm_version": psm, "samples": len(items), "mean": capabilities["mean"],
                         "min": min(values), "max": max(values), "lsl": lsl, "usl": usl,
                         "units": items[0]["units"], "cpk": capabilities["cpk"], "ppk": capabilities["ppk"],
                         "spec_kind": "BOTH" if lsl is not None and usl is not None else "USL" if usl is not None else "LSL",
                         "out_of_spec": sum((lsl is not None and value < lsl) or (usl is not None and value > usl) for value in values),
                         "unit_count": len({row["serial"] for row in records})})
        xrefs = [row for row in self._binning_generic_product_xref
                 if row["PRODUCT_LINE"] == filters["family"]]
        current_version = max((row["VERSION"] for row in xrefs), default=None)
        xrefs = [row for row in xrefs if row["VERSION"] == current_version]
        return {"rows": rows, "units": len({row["serial"] for row in records}),
                "current_product_line_version": str(current_version) if current_version is not None else None,
                "options": {
                    "generic_groups": sorted({str(row["GENERIC_PRODUCT_ID"]) for row in xrefs if row.get("GENERIC_PRODUCT_ID") is not None}),
                    "jde_products": sorted({str(row["JDE_PRODUCT_ID"]) for row in xrefs if row.get("JDE_PRODUCT_ID") is not None}),
                    "psm_versions": [13] if records or not filters.get("date_from") else [],
                }}

    def binning_parameter_series(self, filters, parameters):
        if isinstance(parameters, str):
            parameters = [parameters]
        records = [row for row in self._fixture_binning_parameter_rows(filters)
                   if row["parameter"] in parameters
                   and row["jde_product_id"] == filters.get("jde_product_id")
                   and row["psm_version"] == filters.get("psm_version")]
        records.sort(key=lambda row: row["created"])
        series = []
        for parameter in parameters:
            matched = [row for row in records if row["parameter"] == parameter]
            points = [{"id": row["id"], "serial": row["serial"], "value": row["value"],
                       "time": row["created"].isoformat(), "status": row["status"],
                       "lsl": row["lsl"], "usl": row["usl"], "units": row["units"],
                       "psm_version": row["psm_version"]} for row in matched]
            first = matched[0] if matched else {}
            series.append({"parameter": parameter, "points": points, "total_points": len(points),
                           "units": first.get("units"), "lsl": first.get("lsl"), "usl": first.get("usl")})
        points = series[0]["points"] if series else []
        first = records[0] if records else {}
        return {"points": points, "total_points": sum(item["total_points"] for item in series), "too_many_points": False,
                "parameter": parameters[0] if parameters else None, "series": series,
                "jde_product_id": filters.get("jde_product_id"),
                "psm_version": filters.get("psm_version"), "units": first.get("units"),
                "lsl": first.get("lsl"), "usl": first.get("usl"),
                "current_product_line_version": str(max((row["VERSION"] for row in self._binning_generic_product_xref
                    if row["PRODUCT_LINE"] == filters["family"]), default=""))}

    def iter_binning_parameter_records(self, filters):
        for row in self._fixture_binning_parameter_rows(filters):
            yield {
                "PRODUCT_LINE": row["product_line"], "PRODUCT_LINE_VERSION": row["version"],
                "GN_GROUP": row["generic_product_id"], "SERIAL_NO": row["serial"],
                "JDE_PRODUCT_ID": row["jde_product_id"], "PSM_VERSION": row["psm_version"],
                "PARAMETER_NAME": row["parameter"], "PARAMETER_VALUE": row["value"],
                "UNITS": row["units"], "PARAMETER_DATE": row["created"],
                "TESTHEADER_ID": None, "PARAMETER_RESULT": row["status"],
                "BINNING_DATE": row["bin_time"], "BIN_SEQ_NO": row["bin_seq_no"],
                "LSL": row["lsl"], "USL": row["usl"],
                "OUT_OF_SPEC": "Y" if (row["lsl"] is not None and row["value"] < row["lsl"])
                    or (row["usl"] is not None and row["value"] > row["usl"]) else "N",
            }

    def iter_binning_records(self, filters):
        from ..binning import RECORD_COLUMNS
        candidates = [row for row in self._binning_header if self._binning_matches(row, filters)]
        generic_by_jde = {
            (row.get("PRODUCT_LINE"), row.get("VERSION"), row.get("JDE_PRODUCT_ID")): row.get("GENERIC_PRODUCT_ID")
            for row in self._binning_generic_product_xref
        }
        latest_sequences = {}
        for row in candidates:
            key = (row.get("PRODUCT_LINE"), row.get("VERSION"), row.get("SERIAL_NO"))
            latest_sequences[key] = max(latest_sequences.get(key, float("-inf")),
                                        self._binning_sequence_number(row.get("BIN_SEQ_NO")))
        rows = []
        for row in candidates:
            sequence_key = (row.get("PRODUCT_LINE"), row.get("VERSION"), row.get("SERIAL_NO"))
            if self._binning_sequence_number(row.get("BIN_SEQ_NO")) != latest_sequences[sequence_key]:
                continue
            if not self._binning_status_matches(row, filters.get("status", "ALL")):
                continue
            if self._binning_missing_generic_rule(row):
                continue
            record = dict((column, row.get(column)) for column in RECORD_COLUMNS)
            record["GENERIC_PRODUCT_ID"] = generic_by_jde.get(
                (row.get("PRODUCT_LINE"), row.get("VERSION"), row.get("JDE_PRODUCT_ID")))
            rows.append(record)
        rows.sort(key=lambda row: (str(row.get("BINH_BIN_DATETIME") or ""),
                                  str(row.get("SERIAL_NO") or ""), str(row.get("JDE_PRODUCT_ID") or "")), reverse=True)
        return iter(rows)

    # -- custom query (demo) ----------------------------------------------
    def run_custom(self, raw_sql: str, binds: dict, row_cap: int, timeout_secs=None) -> dict:
        """Validate + execute a SELECT against the fixtures.

        The fixture backend has no SQL engine, so it understands the canonical
        shape ``SELECT <cols|*> FROM <view> [WHERE SERIALNUMBER = :sn]`` plus an
        optional simple equality / LIKE on a single indexed column. The SQL is
        still run through the SELECT-only validator first. For richer ad-hoc SQL,
        point the app at a live Oracle DB (MTDS_DATA_BACKEND=oracle).
        """
        from ..security import validate_select  # local import to avoid cycle
        import re
        validated = validate_select(raw_sql)
        sql = validated.sql
        simple = re.fullmatch(
            r"SELECT\s+(?:\*|[A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)\s+FROM\s+[A-Za-z_][A-Za-z0-9_]*"
            r"(?:\s+WHERE\s+[A-Za-z_][A-Za-z0-9_]*\s*(?:=|LIKE)\s*(?::[A-Za-z_][A-Za-z0-9_]*|'(?:[^']|'')*'))?"
            r"(?:\s+ORDER\s+BY\s+[A-Za-z_][A-Za-z0-9_]*(?:\s+(?:ASC|DESC))?)?", sql, re.I | re.S)
        if not simple:
            raise FilterError("Fixture mode supports a single-view SELECT with one equality/LIKE filter and optional ORDER BY. Use Oracle for joins, aggregates or multiple filters.")
        binds = {str(key).lower(): value for key, value in (binds or {}).items()}

        m = re.search(r"from\s+([a-zA-Z0-9_]+)", sql, re.IGNORECASE)
        if not m:
            raise FilterError("Could not find a FROM <view> clause.")
        view = m.group(1).lower()
        view_to_key = {TABLES[k]["view"].lower(): k for k in TABLES}
        if view not in view_to_key:
            raise FilterError(
                f"Unknown view '{view}'. Known views: "
                + ", ".join(sorted(view_to_key)))
        tk = view_to_key[view]
        rows = list(self._data[tk])

        # Apply a single simple WHERE col = :bind / col = 'literal' / LIKE.
        wm = re.search(
            r"where\s+([a-zA-Z0-9_]+)\s*(=|like)\s*(:([a-zA-Z0-9_]+)|'((?:[^']|'')*)')",
            sql, re.IGNORECASE)
        if wm:
            col = wm.group(1).upper()
            op = wm.group(2).lower()
            bind_name = wm.group(4)
            literal = wm.group(5)
            if col not in TABLES[tk]["columns"]:
                raise FilterError(f"Unknown column '{col}'.")
            if bind_name and bind_name.lower() not in binds:
                raise FilterError(f"Missing bind value :{bind_name}.")
            value = binds.get(bind_name.lower()) if bind_name else literal.replace("''", "'")
            if value is None:
                rows = []
            elif op == "like":
                pattern = re.escape(str(value)).replace("%", ".*").replace("_", ".")
                rows = [row for row in rows if row.get(col) is not None and re.fullmatch(pattern, str(row[col]), re.S)]
            else:
                target = str(value) if col == "PARTNUMBER" else coerce_value(tk, col, value)
                rows = [row for row in rows if target is not None and row.get(col) is not None and
                        (str(row[col]) if col == "PARTNUMBER" else coerce_value(tk, col, row[col])) == target]

        # Column projection.
        colmatch = re.search(r"select\s+(.*?)\s+from", sql,
                             re.IGNORECASE | re.DOTALL)
        cols = TABLES[tk]["columns"]
        if colmatch and colmatch.group(1).strip() != "*":
            requested = [c.strip().upper()
                         for c in colmatch.group(1).split(",")]
            unknown = [column for column in requested if column not in TABLES[tk]["columns"]]
            if unknown:
                raise FilterError("Unknown columns: " + ", ".join(unknown))
            cols = requested

        order = re.search(r"ORDER\s+BY\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+(ASC|DESC))?", sql, re.I)
        if order:
            column, direction = order.group(1).upper(), (order.group(2) or "ASC").upper()
            if column not in TABLES[tk]["columns"]:
                raise FilterError(f"Unknown sort column '{column}'.")
            present = [row for row in rows if row.get(column) is not None]
            missing = [row for row in rows if row.get(column) is None]
            present.sort(key=lambda row: coerce_value(tk, column, row[column]), reverse=direction == "DESC")
            rows = present + missing
        total = len(rows)
        capped = total > row_cap
        rows = rows[:row_cap]
        out_rows = [{c: r.get(c) for c in cols} for r in rows]
        return {
            "rows": out_rows, "columns": cols, "total": total,
            "row_cap": row_cap, "capped": capped, "sql": sql,
        }


def _within_spec(r):
    """Return True (in spec), False (out of spec), or None (cannot evaluate)."""
    v = r.get("VALUEMEAN")
    if not isinstance(v, (int, float)):
        return None
    comp = (r.get("COMPOPERATOR") or "").upper()
    smin, smax = r.get("SPECMIN"), r.get("SPECMAX")
    has_min = isinstance(smin, (int, float))
    has_max = isinstance(smax, (int, float))
    if comp == "GELE":
        if has_min and has_max:
            return smin <= v <= smax
        if has_min:
            return v >= smin
        if has_max:
            return v <= smax
        return None
    if comp in ("GE", "GT"):
        return (v >= smin) if has_min else None
    if comp in ("LE", "LT"):
        return (v <= smax) if has_max else None
    # LOG / unknown comparators: fall back to result if no usable spec.
    if has_min and has_max:
        return smin <= v <= smax
    if has_min:
        return v >= smin
    if has_max:
        return v <= smax
    return None


def _capability(values, smin, smax):
    n = len(values)
    if n == 0:
        return {"n": 0}
    mean = sum(values) / n
    var = sum((x - mean) ** 2 for x in values) / (n - 1) if n > 1 else 0.0
    std = var ** 0.5
    out = {"n": n, "mean": round(mean, 6), "std": round(std, 6),
           "min": round(min(values), 6), "max": round(max(values), 6),
           "cp": None, "cpk": None}
    has_min = isinstance(smin, (int, float))
    has_max = isinstance(smax, (int, float))
    if std > 0 and has_min and has_max:
        out["cp"] = round((smax - smin) / (6 * std), 3)
        cpu = (smax - mean) / (3 * std)
        cpl = (mean - smin) / (3 * std)
        out["cpk"] = round(min(cpu, cpl), 3)
    elif std > 0 and has_max:
        out["cpk"] = round((smax - mean) / (3 * std), 3)
    elif std > 0 and has_min:
        out["cpk"] = round((mean - smin) / (3 * std), 3)
    return out
