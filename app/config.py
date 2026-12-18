"""Application configuration, sourced entirely from environment variables.

A local ``.env`` file (copied from ``.env.example``) is loaded automatically via
python-dotenv, so values can be set there instead of exported in the shell.
Real environment variables still take precedence over ``.env`` entries.

Nothing here writes to the database. The DB account is expected to be a
dedicated *read-only* Oracle user; the app additionally enforces SELECT-only
at the application layer (see app.security).
"""
import os

# Load .env from the project root (one level above this package), if present.
try:
    from dotenv import load_dotenv
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    load_dotenv(os.path.join(_ROOT, ".env"))
except Exception:
    # python-dotenv is optional; real env vars still work without it.
    pass


def _bool(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


class Config:
    APP_VERSION = "1.0.0"

    # --- Flask ---
    SECRET_KEY = os.environ.get("MTDS_SECRET_KEY", "dev-only-change-me")
    JSON_SORT_KEYS = False

    # --- Server ---
    HOST = os.environ.get("MTDS_HOST", "127.0.0.1")
    PORT = int(os.environ.get("MTDS_PORT", "5000"))

    # --- Data source -------------------------------------------------------
    # DATA_BACKEND = "fixture" (default, no DB needed) or "oracle".
    DATA_BACKEND = os.environ.get("MTDS_DATA_BACKEND", "fixture").lower()

    # Comma-separated exact product-family names permitted in built-in queries.
    PRODUCT_FAMILIES = tuple(dict.fromkeys(
        value.strip().upper() for value in os.environ.get(
            "MTDS_PRODUCT_FAMILIES", "S29,S32,D2,M2,H10,H11,H13").split(",")
        if value.strip()))
    if not PRODUCT_FAMILIES:
        raise ValueError("MTDS_PRODUCT_FAMILIES must contain at least one family.")

    # --- Oracle connection (only used when DATA_BACKEND == "oracle") -------
    ORACLE_USER = os.environ.get("MTDS_ORACLE_USER", "")
    ORACLE_PASSWORD = os.environ.get("MTDS_ORACLE_PASSWORD", "")
    # Either a full DSN/easy-connect string, or host+port+service.
    ORACLE_DSN = os.environ.get("MTDS_ORACLE_DSN", "")
    ORACLE_HOST = os.environ.get("MTDS_ORACLE_HOST", "")
    ORACLE_PORT = int(os.environ.get("MTDS_ORACLE_PORT", "1521"))
    ORACLE_SERVICE = os.environ.get("MTDS_ORACLE_SERVICE", "")
    # Optional schema/owner prefix for the views, e.g. "TDS".
    ORACLE_SCHEMA = os.environ.get("MTDS_ORACLE_SCHEMA", "")
    # Owner for the automatic-binning tables exported as BINNING.*.
    BINNING_SCHEMA = os.environ.get("MTDS_BINNING_SCHEMA", "BINNING")
    # Connection-pool sizing.
    ORACLE_POOL_MIN = int(os.environ.get("MTDS_ORACLE_POOL_MIN", "1"))
    ORACLE_POOL_MAX = int(os.environ.get("MTDS_ORACLE_POOL_MAX", "8"))
    ORACLE_POOL_INCREMENT = int(os.environ.get("MTDS_ORACLE_POOL_INCREMENT", "1"))
    # Thin mode is the default. Thick mode requires Oracle Instant Client.
    ORACLE_THICK = _bool("MTDS_ORACLE_THICK", False)
    ORACLE_LIB_DIR = os.environ.get("MTDS_ORACLE_LIB_DIR", "")
    # Reference catalog view names. These are tiny dimension tables that source
    # the filter dropdowns (families/parts, operations/steps, parameters)
    # instead of running `SELECT DISTINCT` against the huge fact tables. Set
    # them here if your schema uses different names.
    REF_VIEW_PRODUCT = os.environ.get("MTDS_REF_VIEW_PRODUCT", "PRODUCTDATA_V")
    REF_VIEW_OPSTEP = os.environ.get("MTDS_REF_VIEW_OPSTEP", "OPERATIONSTEP_V")
    REF_VIEW_PARAMETER = os.environ.get("MTDS_REF_VIEW_PARAMETER", "PARAMETER_V")
    # Source the filter dropdowns/cascade from the fact views (testheader_v +
    # testheaderstep_v) instead of the reference catalog views above. Set true
    # when the reference views don't exist or are stale. Parameters always come
    # from measurementparameter_v (no parameter column exists on the headers).
    LOOKUPS_FROM_FACTS = _bool("MTDS_LOOKUPS_FROM_FACTS", True)

    # --- Fetch tuning (performance) ----------------------------------------
    # python-oracledb fetches in batches; the thin-mode default arraysize (100)
    # means many network round-trips when pulling thousands of rows, which is
    # why a query that's "instant" in SQL Developer (which only fetches the
    # first screenful) can feel slow here. Larger values cut round-trips at the
    # cost of memory. prefetchrows lets the first execute() also pull rows.
    ORACLE_ARRAYSIZE = int(os.environ.get("MTDS_ORACLE_ARRAYSIZE", "1000"))
    ORACLE_PREFETCHROWS = int(os.environ.get("MTDS_ORACLE_PREFETCHROWS", "1000"))
    # Skip the per-request `SET TRANSACTION READ ONLY` round-trip (the DB
    # account is already read-only). Leave on only if you rely on it.
    ORACLE_SET_READ_ONLY = _bool("MTDS_ORACLE_SET_READ_ONLY", False)

    # --- Safety / limits ---------------------------------------------------
    # Hard ceiling on rows any single query (incl. custom queries) may return.
    MAX_ROW_CAP = int(os.environ.get("MTDS_MAX_ROW_CAP", "5000"))
    # Default page size for grids.
    DEFAULT_PAGE_SIZE = int(os.environ.get("MTDS_DEFAULT_PAGE_SIZE", "50"))
    MAX_PAGE_SIZE = int(os.environ.get("MTDS_MAX_PAGE_SIZE", "500"))
    # Default recency window (days) for building lookup lists and the default
    # dashboard range. Mirrors a `WHERE STARTTIME > SYSDATE - :days` query
    # against testheader_v. 0 = no time limit (scan all available data).
    LOOKBACK_DAYS = int(os.environ.get("MTDS_LOOKBACK_DAYS", "7"))
    # Per-statement timeout (seconds) for Oracle queries. A runaway/slow query
    # is aborted with an error instead of hanging the page. 0 = no timeout.
    QUERY_TIMEOUT_SECS = int(os.environ.get("MTDS_QUERY_TIMEOUT_SECS", "30"))
    # The parameter-name dropdown is sourced from a bounded recent slice of the
    # (huge) measurement view rather than a full-table DISTINCT. Tune how big a
    # slice to dedupe; larger = more complete list but slower.
    PARAM_SAMPLE_ROWS = int(os.environ.get("MTDS_PARAM_SAMPLE_ROWS", "200000"))
    # Date bound (days) on that slice — a small window keeps it an index range
    # scan and avoids the global sort that was timing out.
    PARAM_LOOKBACK_DAYS = int(os.environ.get("MTDS_PARAM_LOOKBACK_DAYS", "2"))
    # Set 0 to skip the parameter lookup entirely (dropdown becomes free text).
    PARAM_LOOKUP_ENABLED = _bool("MTDS_PARAM_LOOKUP_ENABLED", True)
    # Require at least one upstream filter (family/part/operation/step) before
    # populating the parameter dropdown. Without this guard, opening the Trend
    # page would trigger a full-measurement DISTINCT scan (30–60s on cold cache)
    # that almost always returns more values than a human can scroll through
    # anyway. Set 0 to restore the old "fetch everything on first load" behavior.
    PARAM_REQUIRE_UPSTREAM_FILTER = _bool("MTDS_PARAM_REQUIRE_UPSTREAM_FILTER", True)
    # Cache the lookups payload server-side for this many seconds so it runs
    # once, not on every page navigation. 0 disables caching. The default of 1h
    # matches the dependent-lookup cache; the underlying DISTINCT scans are
    # expensive and the lookups are stable for far longer than a few minutes.
    LOOKUPS_CACHE_SECS = int(os.environ.get("MTDS_LOOKUPS_CACHE_SECS", "3600"))
    # The base /api/lookups call previously eagerly ran _distinct_parameters,
    # which scans the measurement view and can take 30–60s. With this flag on,
    # the parameter list is left out of the base lookups payload and only
    # populated on demand (via /api/lookups/dependent?include_parameters=1 or a
    # cascade refresh). Pages that don't need parameter dropdowns (Dashboard,
    # Yield, Explorer) thus avoid the slow scan entirely.
    LOOKUPS_DEFER_PARAMETERS = _bool("MTDS_LOOKUPS_DEFER_PARAMETERS", True)
    # Cache the cascading (dependent) lookups per selection-combo for this many
    # seconds. These recompute several DISTINCT scans, so a 1h cache makes
    # clicking through filters feel instant. 0 disables.
    DEPENDENT_LOOKUPS_CACHE_SECS = int(os.environ.get("MTDS_DEPENDENT_LOOKUPS_CACHE_SECS", "3600"))
    # Default date window (days) for the Parameter Trend plot when the user
    # hasn't picked an explicit range. Keeps the measurement scan bounded/fast.
    TREND_LOOKBACK_DAYS = int(os.environ.get("MTDS_TREND_LOOKBACK_DAYS", "30"))
    # Max points fetched for a single run chart by default. The run chart keeps
    # the MOST RECENT N points in the window. 2000 gives a dense, useful trend.
    TREND_MAX_POINTS = int(os.environ.get("MTDS_TREND_MAX_POINTS", "2000"))
    # Hard ceiling when the user toggles "show all data" in the run chart popup.
    # Protects the browser/DB from an unbounded pull on a huge parameter.
    TREND_MAX_POINTS_ALL = int(os.environ.get("MTDS_TREND_MAX_POINTS_ALL", "100000"))
    # Order the run-chart fetch by STARTTIME DESC so we get the most-recent N
    # points deterministically. Requires an index on STARTTIME (or
    # (PARAMETERNAME, STARTTIME)) to be fast; if your schema lacks one and the
    # sort is slow, set this to 0 to skip the ORDER BY (points are then sorted
    # client-side from whatever the window returns).
    TREND_ORDER_BY_TIME = _bool("MTDS_TREND_ORDER_BY_TIME", True)
    # Add an /*+ FIRST_ROWS(n) */ optimizer hint to the run chart query so Oracle
    # plans for fast first-row retrieval via a STARTTIME index range scan,
    # instead of a plan tuned for the full result set. Usual fix for "instant in
    # SQL Developer, slow in the app".
    TREND_USE_FIRST_ROWS_HINT = _bool("MTDS_TREND_USE_FIRST_ROWS_HINT", True)
    # Per-statement timeout (seconds) specifically for the run-chart query. The
    # global QUERY_TIMEOUT_SECS can be short; the trend plot is allowed a bit
    # more headroom. 0 = inherit the global timeout.
    TREND_QUERY_TIMEOUT_SECS = int(os.environ.get("MTDS_TREND_QUERY_TIMEOUT_SECS", "0"))
    # Warm the connection pool at startup with a trivial query, so the FIRST
    # real user request doesn't pay connection-establishment + library-cache
    # warmup latency. This is a big part of why the first query looked far
    # slower than subsequent ones.
    ORACLE_WARMUP_ON_START = _bool("MTDS_ORACLE_WARMUP_ON_START", True)

    # Explorer: bounded requests, explicit run-chart controls.
    RUN_CHART_CACHE_SECS = int(os.environ.get("MTDS_RUN_CHART_CACHE_SECS", "30"))
    EXPLORER_RUN_MAX_DAYS = int(os.environ.get("MTDS_EXPLORER_RUN_MAX_DAYS", "31"))
    EXPLORER_RUN_TIMEOUT_SECS = max(1, int(os.environ.get("MTDS_EXPLORER_RUN_TIMEOUT_SECS", "60")))
    EXPLORER_RUN_MAX_TIMEOUT_SECS = max(EXPLORER_RUN_TIMEOUT_SECS, int(os.environ.get("MTDS_EXPLORER_RUN_MAX_TIMEOUT_SECS", "300")))
    ARRAY_CHART_MAX_POINTS = int(os.environ.get("MTDS_ARRAY_CHART_MAX_POINTS", "5000"))

    CUSTOM_QUERY_TIMEOUT_SECS = max(1, int(os.environ.get("MTDS_CUSTOM_QUERY_TIMEOUT_SECS", "30")))

    # --- Auth gate ---------------------------------------------------------
    # Simple shared-token gate. In production, replace with SSO/LDAP.
    AUTH_ENABLED = _bool("MTDS_AUTH_ENABLED", False)
    AUTH_TOKEN = os.environ.get("MTDS_AUTH_TOKEN", "")

    # --- Image share (optional thumbnails) ---------------------------------
    # If a UNC/share root is reachable & mounted, map the path prefix here so
    # the app can attempt to serve thumbnails. Left blank => metadata only.
    IMAGE_SHARE_ROOT = os.environ.get("MTDS_IMAGE_SHARE_ROOT", "")

    @classmethod
    def effective_dsn(cls) -> str:
        if cls.ORACLE_DSN:
            return cls.ORACLE_DSN
        if cls.ORACLE_HOST and cls.ORACLE_SERVICE:
            return f"{cls.ORACLE_HOST}:{cls.ORACLE_PORT}/{cls.ORACLE_SERVICE}"
        return ""
