"""Query primitives shared by both data backends.

A :class:`QuerySpec` is a backend-neutral, safe description of a list query:
which table, which equality/range filters, sort, and pagination. Both the
Oracle backend (parameterized SQL) and the fixture backend (in-memory) consume
the same spec, so filtering semantics stay identical.

All user input arrives as filter *values*, never as SQL fragments. Column names
are validated against the canonical column lists, and only a fixed set of
operators is allowed — so no spec can produce a write or an injection.
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any

from ..columns import TABLES, column_type

# Allowed filter operators. Each maps to safe SQL and an in-memory predicate.
ALLOWED_OPS = {"eq", "ne", "gte", "lte", "gt", "lt", "like", "in"}

# Indexed / safe-to-filter keys that satisfy the "bounded query" rule.
BOUNDED_KEYS = {"SERIALNUMBER", "TESTHEADERID", "TESTHEADERSTEPID"}


class FilterError(ValueError):
    pass


@dataclass
class Filter:
    column: str
    op: str
    value: Any

    def validate(self, table_key: str) -> None:
        if self.column not in TABLES[table_key]["columns"]:
            raise FilterError(f"Unknown column '{self.column}' for {table_key}.")
        if self.op not in ALLOWED_OPS:
            raise FilterError(f"Unsupported operator '{self.op}'.")


@dataclass
class QuerySpec:
    table_key: str
    filters: list[Filter] = field(default_factory=list)
    date_column: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    sort_by: str | None = None
    sort_dir: str = "asc"
    page: int = 1
    page_size: int = 50
    columns: list[str] | None = None  # subset; defaults to all canonical cols

    def validate(self, max_page_size: int) -> None:
        if self.table_key not in TABLES:
            raise FilterError(f"Unknown table '{self.table_key}'.")
        cols = TABLES[self.table_key]["columns"]
        for f in self.filters:
            f.validate(self.table_key)
        if self.date_column and self.date_column not in cols:
            raise FilterError(f"Unknown date column '{self.date_column}'.")
        if self.sort_by and self.sort_by not in cols:
            raise FilterError(f"Unknown sort column '{self.sort_by}'.")
        if self.sort_dir not in ("asc", "desc"):
            raise FilterError("sort_dir must be 'asc' or 'desc'.")
        if self.columns:
            for c in self.columns:
                if c not in cols:
                    raise FilterError(f"Unknown column '{c}'.")
        self.page = max(1, int(self.page))
        self.page_size = max(1, min(int(self.page_size), max_page_size))


# --------------------------------------------------------------------------
# Defensive value coercion
# --------------------------------------------------------------------------
def coerce_int(v, default=None):
    """PARTNUMBER / OPERATIONSTEPID etc. may arrive as strings."""
    if v is None or v == "":
        return default
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def coerce_float(v, default=None):
    if v is None or v == "":
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def parse_dt(v):
    """Parse an ISO-ish datetime string. Returns None on failure (never raises).

    Used for STARTTIME/ENDTIME etc. Opaque columns (PRODUCTID) are never sent
    here.
    """
    if v is None or v == "":
        return None
    if isinstance(v, datetime.datetime):
        return v
    if isinstance(v, datetime.date):
        return datetime.datetime(v.year, v.month, v.day)
    s = str(v).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def coerce_value(table_key: str, col: str, raw):
    """Coerce a filter/display value according to the column's declared type.

    Opaque columns are returned as-is (string); never parsed as dates.
    """
    t = column_type(table_key, col)
    if t == "opaque":
        return None if raw is None else str(raw)
    if t == "numeric":
        f = coerce_float(raw)
        if f is None:
            return None
        return int(f) if f.is_integer() else f
    if t == "datetime":
        return parse_dt(raw)
    return None if raw is None else str(raw)


def cycle_time_minutes(start, end, precision=2):
    """Compute cycle time in minutes from two datetime-ish values. Null-safe."""
    s, e = parse_dt(start), parse_dt(end)
    if not s or not e:
        return None
    delta = (e - s).total_seconds() / 60.0
    return round(delta, precision) if delta >= 0 else None
