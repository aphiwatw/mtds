# Lumentum LITEVIEW

*Manufacturing test visibility and analysis*

A **read-only** web application for browsing, analyzing, and visualizing
manufacturing test data stored in an existing Oracle/SQL database. The app
serves engineers and quality teams who need to answer questions like *"what's
the yield on this product family this week,"* *"show me every test step for this
serial number,"* and *"let me run a filtered query and export the result."*

It ships with a **fixture backend** (JSON derived from the real sample exports)
so the whole UI is fully demoable with **no live database**.

---

## 1. What it does

Five modules, in a left-nav layout:

| Page | What it gives you |
|------|-------------------|
| **Dashboard** | Units tested, total runs, distinct serials, overall pass rate, first-pass yield; yield-by-operation; daily volume & yield; top failing operations/stations; median cycle-time tiles. Every tile drills through to the Explorer with filters applied. |
| **Test Data Explorer** | The core 3-level drill-down: search by serial / family / part / operation / station / date → Level-1 runs → expand to Level-2 steps (ordered by `SEQ`) → expand a step to Level-3 tabs (Measurements, String Params, Images). Out-of-spec rows highlighted. Per-grid column show/hide, sort, and CSV/XLSX export. |
| **Yield Analysis** | Operation × day/station pass-% heatmap; failure pareto by operation/station/operator; first-pass vs final yield; parameter-level within-spec % (honoring `COMPOPERATOR`). |
| **Custom Query** | A guarded SQL workspace: write a `SELECT`, validate it, run it (bound + capped), export it. Ships the five canonical queries as templates. Save/reload named queries locally. |
| **Serial Genealogy** | Full process route for a serial in time order, pass/fail at each operation, one-click full-report export (all 3 levels, multi-sheet XLSX). |

---

## 2. Data model

A strict 3-level hierarchy. All tables are database **views** (suffix `_v`),
joined on integer ID keys. `SERIALNUMBER` is the natural business key at every
level.

```
testheader_v                       (L1 — one row per unit × operation × run)
  └─ testheaderstep_v              (L2 — one row per step, via TESTHEADERID)
       ├─ measurementparameter_v   (L3 numeric, via TESTHEADERSTEPID)
       ├─ stringparameter_v        (L3 string)
       └─ imagedata_v              (L3 images)
```

The **canonical column list** for each view is taken verbatim from the
customer's `sample_query_statement.docx` and lives in `app/columns.py`. Upstream
spellings are preserved deliberately (including `SOFTWAREAPLICATIONNAME`) — do
not "fix" them; they must match the views.

### Defensive typing
`PARTNUMBER`, `OPERATIONSTEPID`, and the ID columns may arrive as strings and
are coerced to ints. `PRODUCTID` is sometimes a **malformed date** in the
source and is treated as an **opaque string** — never parsed as a date. Nullable
context columns (`SPECIFICATIONREVISION`, spec limits, etc.) never crash the UI.

---

## 3. Quick start (fixture backend — no DB)

**The easy way — run the setup script.** It creates a `.venv`, installs
dependencies, and copies `.env.example` → `.env` for you:

```bash
# Linux / macOS
./setup.sh
source .venv/bin/activate && ./serve.sh

# Windows
setup.bat
serve.bat        # (or double-click it)
```

**Or do it by hand:**

```bash
cd mtds
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # Flask + dotenv + openpyxl for the demo
cp .env.example .env                      # config lives here
python -m app                             # serves on http://127.0.0.1:5000
```

Open <http://127.0.0.1:5000>. Search serial **`NWF4H409GJ`** in the Explorer to
see the real sample data drilled across all three levels.

Out of the box the app runs in **fixture mode** (`MTDS_DATA_BACKEND=fixture`),
so no database is required. The fixture data lives in `app/fixtures/*.json`: the
real `NWF4H409GJ` rows are preserved verbatim, and ~150 synthetic units across
30 days are layered on so the dashboards, heatmaps, pareto, and capability
charts have signal.

---

## 4. Configuration via `.env`

All configuration is read from environment variables. On startup the app loads a
local **`.env`** file (via python-dotenv) from the project root — real shell
environment variables still take precedence over `.env` entries. Copy the
template and edit it:

```bash
cp .env.example .env
```

`.env` is git-ignored; **never commit your real credentials**. `.env.example` is
the committed template and documents every setting.

### Connecting to the real Oracle database

The database account **must be a dedicated read-only user**. Create one and
grant only `SELECT` on the five views:

```sql
-- as a DBA
CREATE USER mtds_ro IDENTIFIED BY "your-strong-password";
GRANT CREATE SESSION TO mtds_ro;
GRANT SELECT ON tds.testheader_v           TO mtds_ro;
GRANT SELECT ON tds.testheaderstep_v       TO mtds_ro;
GRANT SELECT ON tds.measurementparameter_v TO mtds_ro;
GRANT SELECT ON tds.stringparameter_v      TO mtds_ro;
GRANT SELECT ON tds.imagedata_v            TO mtds_ro;
-- Do NOT grant INSERT/UPDATE/DELETE/DDL. The app adds a second layer on top.
```

Then edit your `.env`:

```dotenv
MTDS_DATA_BACKEND=oracle
MTDS_ORACLE_USER=mtds_ro
MTDS_ORACLE_PASSWORD=your-strong-password
# Easy-connect DSN…
MTDS_ORACLE_DSN=dbhost.example.com:1521/TDSPRD
#   …or split it out instead:
# MTDS_ORACLE_HOST=dbhost.example.com
# MTDS_ORACLE_PORT=1521
# MTDS_ORACLE_SERVICE=TDSPRD
MTDS_ORACLE_SCHEMA=TDS          # optional view-owner prefix
```

…and install the driver: `pip install oracledb` (or `pip install -e .[oracle]`).

`python-oracledb` runs in **thin mode** by default (no Oracle client install
required). The backend opens a pooled connection and issues
`SET TRANSACTION READ ONLY` per session as defense-in-depth. If your server
needs thick mode (legacy 10G password verifier `DPY-3015`, or Native Network
Encryption `DPY-3001`), set `MTDS_ORACLE_THICK=1` and, on Windows/macOS,
`MTDS_ORACLE_LIB_DIR` to your Instant Client path.

Verify the connection at <http://127.0.0.1:5000/api/health> — it returns
`{"backend": "oracle", "ok": true}` when the DB is reachable.

> **Both backends are now feature-complete.** The fixture backend computes the
> analytics in Python; the Oracle backend computes the same results in SQL —
> `GROUP BY` aggregations for yield-by-operation, daily volume/yield, yield
> matrix, and failure pareto; an analytic window (`arg_min ... ORDER BY
> STARTTIME` / `KEEP DENSE_RANK FIRST`) for first-pass-vs-final yield; and
> `MEDIAN(...)` for cycle time. Parameter yield and Cp/Cpk fetch the relevant
> measurement rows (capped) and reuse the exact same spec-verdict / capability
> math as the fixture backend, so results are identical across backends.
> Analytics honor the same family / part / operation / station / operator /
> date filters and fall back to the `MTDS_LOOKBACK_DAYS` window when no explicit
> date range is given.

### All environment variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `MTDS_DATA_BACKEND` | `fixture` | `fixture` or `oracle`. |
| `MTDS_ORACLE_USER` / `_PASSWORD` | — | Read-only DB credentials. |
| `MTDS_ORACLE_DSN` | — | Easy-connect string, **or** use HOST/PORT/SERVICE. |
| `MTDS_ORACLE_HOST` / `_PORT` / `_SERVICE` | — / `1521` / — | DSN parts. |
| `MTDS_ORACLE_SCHEMA` | — | Optional owner/schema prefix for the views. |
| `MTDS_ORACLE_THICK` | `0` | Set `1` to enable thick mode (needs Instant Client). |
| `MTDS_ORACLE_LIB_DIR` | — | Instant Client path (Windows/macOS thick mode). |
| `MTDS_ORACLE_POOL_MIN` / `_MAX` / `_INCREMENT` | `1` / `8` / `1` | Pool sizing. |
| `MTDS_MAX_ROW_CAP` | `5000` | Row ceiling for interactive queries; Yield raw CSV exports all matches. |
| `MTDS_DEFAULT_PAGE_SIZE` / `MTDS_MAX_PAGE_SIZE` | `50` / `500` | Grid paging. |
| `MTDS_LOOKBACK_DAYS` | `7` | Recency window for the family/station/operator/parameter dropdowns. In Oracle mode this adds `AND STARTTIME > SYSDATE - :days` to the `SELECT DISTINCT ... FROM testheader_v` lookup queries, so only families seen in the last N days appear. `0` = no time limit. |
| `MTDS_HOST` / `MTDS_PORT` | `127.0.0.1` / `5000` | Server bind address. |
| `MTDS_AUTH_ENABLED` | `0` | Turn on the shared-token gate. |
| `MTDS_AUTH_TOKEN` | — | Token value when auth is enabled. |
| `MTDS_SECRET_KEY` | dev value | Flask session signing key — **set in prod**. |
| `MTDS_IMAGE_SHARE_ROOT` | — | If a UNC/share is mounted, map it here to attempt thumbnails. |

### Auth

A simple shared-token gate is built in. Set `MTDS_AUTH_ENABLED=true` and
`MTDS_AUTH_TOKEN=...`; clients pass it via the `X-Auth-Token` header or a
`?token=` query parameter (cached in the session thereafter). In a real
deployment, replace `require_auth` in `app/__init__.py` with your SSO/LDAP
middleware — every page and API route already goes through it.

---

## 5. SELECT-only enforcement strategy (the safety model)

The database account is read-only, but the app enforces read-only access at the
application layer too. **Defense is layered:**

1. **Read-only DB account.** The granted user can only `SELECT`. This is the
   real backstop.

2. **No SQL built from user input on the list/detail paths.** Every grid query
   is described by a backend-neutral `QuerySpec` (`app/queries/spec.py`): a
   table key, a list of `(column, operator, value)` filters, an optional date
   range, sort, and paging. Column names are validated against the canonical
   lists; operators are restricted to a fixed whitelist
   (`eq, ne, gte, lte, gt, lt, like, in`). The Oracle backend turns that into a
   parameterized statement where **user input only ever appears as bind
   values** — never concatenated into SQL.

3. **SELECT-only validator for the Custom Query page** (`app/security.py`,
   `validate_select`). A whitelist, not a blacklist:
   - Strips `--` and `/* */` comments first (string literals preserved), so
     comments can't smuggle a second statement or hide keywords.
   - Rejects **statement stacking** — at most one statement, only an optional
     trailing `;`.
   - Requires the first significant token to be `SELECT` (or `WITH … SELECT`).
   - Rejects DML/DDL/DCL/TCL/PL-SQL keywords (`INSERT`, `UPDATE`, `DELETE`,
     `MERGE`, `CREATE`, `ALTER`, `DROP`, `TRUNCATE`, `GRANT`, `COMMIT`, `BEGIN`,
     `EXEC`, `DBMS_*`, `UTL_*`, …) appearing as **bareword tokens**. A column
     literally named `update_time` or a forbidden word inside a string literal
     is fine; a real `UPDATE` keyword is not.

4. **Always bounded.** Every list query and every custom query is wrapped with
   a server-side row cap (`MAX_ROW_CAP`, default 5000) and offset/fetch
   pagination. The UI surfaces a warning when a result is capped. List queries
   are filtered by an indexed key (`SERIALNUMBER` / `TESTHEADERID` /
   `TESTHEADERSTEPID`) and/or a date range.

The validator has unit-level coverage of the attack cases (stacked statements,
comment injection, keyword-substring identifiers, forbidden words in string
literals, all DML/DDL forms). See the acceptance checks below.

---

## 6. Project layout

```
mtds/
├── app/
│   ├── __init__.py            # Flask app factory + all routes (pages + /api)
│   ├── __main__.py            # `python -m app` / `mtds` console entrypoint
│   ├── config.py              # env-var configuration (loads .env via dotenv)
│   ├── security.py            # SELECT-only validator (the gatekeeper)
│   ├── columns.py             # canonical column lists + type hints per view
│   ├── exporting.py           # CSV / XLSX builders
│   ├── queries/
│   │   ├── __init__.py        # backend factory + canonical query templates
│   │   ├── spec.py            # QuerySpec / Filter + defensive value coercion
│   │   ├── fixture_backend.py # in-memory backend (default; drives the demo)
│   │   └── oracle_backend.py  # python-oracledb backend (parameterized SELECTs)
│   ├── fixtures/*.json        # seed data (real NWF4H409GJ + synthetic units)
│   ├── templates/             # base.html + one per page
│   └── static/{css,js}/       # white & blue theme + vanilla-JS utilities
├── .env.example              # config template — copy to .env and edit
├── .gitignore                # keeps .env / .venv / caches out of git
├── pyproject.toml            # packaging metadata + console script
├── MANIFEST.in               # sdist data-file inclusion
├── requirements.txt
├── setup.sh / setup.bat      # one-shot setup (venv + deps + .env)
├── serve.sh / serve.bat      # start the server (gunicorn/waitress or dev)
├── openapi.yaml              # API specification
└── README.md
```

---

## 7. How to add a new table or page

**Add a new view/table:**
1. Add an entry to `TABLES` in `app/columns.py`: the `view` name, `pk`, the
   verbatim `columns` list, and the `numeric` / `datetime` / `opaque` sets.
2. The generic `/api/data` and `/api/export` endpoints work immediately for the
   new table — they're driven entirely by `TABLES`.
3. If you want it in the fixture demo, drop a `app/fixtures/<key>.json` file and
   it's loaded automatically.
4. For Oracle analytics on the new table, add aggregation methods to
   `OracleBackend` mirroring the ones in `FixtureBackend`.

**Add a new page:**
1. Add a route in `app/__init__.py` that renders a template, plus any `/api/...`
   endpoint(s) it needs (build a `QuerySpec` or call a backend method — never
   concatenate SQL).
2. Create `app/templates/<page>.html` extending `base.html`; add a nav entry in
   `base.html`.
3. Use the helpers in `static/js/common.js` (`MTDS.api`, `MTDS.renderGrid`,
   `MTDS.columnPicker`, chart helpers) for consistency.

---

## 8. Acceptance checks (all verified)

- **Serial drill-down matches the canonical queries.** Searching `NWF4H409GJ`
  returns its 20 `testheader_v` runs spanning all 13 operations; a run expands
  to its `testheaderstep_v` steps (the `POWER_SCREEN_TEST` run has 13);
  measurements show all **33** canonical columns, string params **29**, images
  their full set — column-for-column with `sample_query_statement.docx`.
- **Dashboard yield = passed/total** computed directly from `testheader_v` for
  the same filter.
- **Custom Query rejects** any non-`SELECT`, any stacked statement, and comment
  injection — and always applies the row cap.
- **No code path emits a write.** List/detail/export use bound parameters from a
  validated `QuerySpec`; custom queries pass the SELECT-only validator and are
  wrapped in a capped outer `SELECT`; the DB account is read-only.

---

## 9. Notes

- Charts use Chart.js (CDN) and are responsive and PNG-exportable.
- Exports (CSV + XLSX) respect the current filters and column selection.
- Images live on network shares; the app shows metadata + path + `FILEEXIST`
  and only attempts a thumbnail when `MTDS_IMAGE_SHARE_ROOT` is configured and
  reachable — it never assumes direct HTTP access to the share.
- Replace the tech stack freely; the data model, pages, and safety rules are the
  parts that matter.


## Product-family scope and page filters

Set `MTDS_PRODUCT_FAMILIES=S29,S32,D2,M2,H10,H11,H13` in `.env` and restart
for changes to take effect. Built-in data queries, exports, analytics and
lookups are restricted to these exact family names. Custom SQL remains an
advanced SELECT workspace: include your own product-family predicate there.
Fixture rows outside the configured list are excluded, so sample serials may
return no data with the default list.

The Dashboard filters by product family and Datetime FROM/TO. Explorer searches
by serial number only. Yield Analysis filters by product family. Trend filters
by product family with Last 24 hours / Last 7 days quick buttons and a custom
datetime FROM/TO range; choose the
measurement in the chart's Parameter control. PASS, DONE and Passed all count
as successful outcomes, ignoring case and surrounding whitespace.

Dashboard duration shortcuts: **Last 24 hours**, **Last 3 days**, or **Custom**.
Yield Analysis duration shortcuts: **Last 24 hours**, **Last 3 days**, **Last 7 days**,
or **Custom**. Both default to the last 24 hours. Quick buttons reload charts
immediately; Custom reveals datetime FROM/TO fields, then **Apply** loads that
period. Refresh recomputes the current rolling period.

The Manufacturing Dashboard also shows the **latest 500 testheader rows** for
its selected product family and period, ordered by STARTTIME descending
(TESTHEADERID breaks ties; missing start times appear last). The scrollable
table includes all testheader columns and serial links into Explorer. Apply,
Refresh and duration shortcuts reload it. `MTDS_MAX_ROW_CAP` still applies if
configured below 500. Data is available at `/api/dashboard/latest`.

### Lookup-free page loading

Product-family options are rendered from `MTDS_PRODUCT_FAMILIES` in `.env`.
No page queries the database for family, part, operation, station, operator or
parameter lists. Explorer provides measurement run charts directly under each step.
The legacy `/api/lookups` and `/api/lookups/dependent` endpoints return only
the configured families and empty lists for other dimensions, without database
access. Dashboard and Yield wait for Apply or a duration button before querying
analytics; Dashboard's latest-500 table follows the same behavior.

Dashboard chart queries preserve the filtered Oracle view query block with
`NO_MERGE`, avoiding the full-view aggregate plan that timed out. Analytics
still include every matching run in the chosen period. The latest-500 table
shows SERIALNUMBER, PARTNUMBER, OPERATIONNAME, STARTTIME, CYCLETIME, and RESULT.
Missing or negative cycle times are displayed as unavailable.


## Explorer data structure and workbook samples

The supplied `TDS_DATA_STRUCTURE.xlsx` and `TDS_SAMPLE_DATA.xlsx` describe:

| Level | View | Relationship / content |
|---|---|---|
| Run | `TESTHEADER_V` | `TESTHEADERID`; serial, family, operation and run times. |
| Step | `TESTHEADERSTEP_V` | `TESTHEADERID` links to the run; `TESTHEADERSTEPID` identifies the step; ordered by `SEQ`. Temperature, test type, sample rate and miscellaneous conditions belong here. |
| Numeric | `MEASUREMENTPARAMETER_V` | Values, specs and parameter conditions linked by `TESTHEADERSTEPID`. Only this dataset offers historical run charts. |
| String | `STRINGMEASUREMENT_V` | Actual `VALUESTRING` records; `STRINGPARAMETER_V` describes parameter definitions. |
| Image | `IMAGEDATA_V` | Step-owned image paths and archive locations. |
| Attachment | `ATTACHMENTDATA_V` | Step-owned attachments. The connected view uses `ATTACHMENTFLENAME` for the source path; the workbook calls it `FILENAMELONG`. |
| Array | `ARRAYDATA_V` | Step-owned arrays identified by `ARRAYDATAID` and `ARRAYPARAMETERID`; `ARRAYVALUE` contains semicolon-separated samples; preserve `ARRAYPOSITION`. |

Search the exact serial **S32-2GVT91** to exercise the imported workbook samples
in fixture mode. The original workbook files are unchanged. The fixture loader
preserves numeric decimal precision. Step tabs load only when opened; arrays
load metadata first, then fetch values on **Plot array**. Each array can export
all raw samples to CSV, including original precision and sample positions.
Large charts show an explicitly labeled, evenly spaced subset of up to
`MTDS_ARRAY_CHART_MAX_POINTS` (default 5000); CSV includes every sample.

Attachments download through their owning step and database record ID. Network
files must be readable by the service account. Downloads use `ARCHIVEFILENAME`
first, then `ATTACHMENTFLENAME`, exactly as stored in the database, without
remapping folders. Missing files produce a visible message.

Measurement run charts automatically load the latest 500 points by default,
scoped to the same product, operation and step. Choose **Number of data points**
for an editable latest-point count, or **Custom datetime duration** to enter
Start/End and click **Plot**. Duration mode returns all matching points instead
of using the point-count input. Family, operation, step, parameter ID, and temperature
retain measurement context. Wider production charts use a header-driven Oracle
query plan. Requests enforce `MTDS_EXPLORER_RUN_MAX_DAYS` (31 by default) and
the selected timeout (`MTDS_EXPLORER_RUN_TIMEOUT_SECS`, 60 seconds by default). Timeout
messages offer narrower controls instead of presenting a false empty dataset.

Regression checks: `python -B -m unittest test_filters test_explorer -v`.
Frontend logic checks: `node test_explorer_ui.cjs` with a Node runtime.

The standalone Parameter Trend page has been removed. Measurement run charts remain in Explorer; Serial Genealogy remains available.


Explorer measurement tables omit STATUS and CONDITIONS, including the column
picker. Opening a measurement run chart automatically requests the latest 500
matching points for the same product, operation and step. The numeric point
count is editable without a fixed point ceiling. Start/End show the first/last
returned point times in point-count mode. Changing points refreshes that request.
Select Custom datetime duration to edit Start/End and click Plot; the entered
bounds are preserved after loading and when changing scope. The Last 24 hours
button is removed. Latest-point searches use daily indexed batches within the
configured Explorer search horizon (31 days by default); if fewer points are
found, the chart states this horizon and allows entering an older period.


Measurement run charts include an exploratory **mean +/-3 sigma band** (total
width **6 sigma**) without requiring specification limits. Sigma is the sample
standard deviation (`n-1`) of the displayed numeric observations. The API
returns `six_sigma` with mean, sigma, LCL, UCL, width and outside-point count;
points include a Z-score and outside-band flag. Charts show mean/LCL/UCL lines
and red triangles for points strictly beyond the band. Spec limits, when
available, remain separate. Estimates recalculate with the selected points,
period and scope; they are not a frozen production-control baseline. At least
two points are required; constant values give zero-width limits. No additional
database query is needed. Method reference:
https://www.itl.nist.gov/div898/handbook/pmc/section3/pmc31.htm


### Custom Query workspace

Custom Query supports named bind parameters as JSON (strings, numbers, null),
read-only validation, user-selected row limits and statement timeouts, and
Ctrl+Enter to run. Templates cover every supported view, including actual
string values, attachment records and array metadata; the column reference is
local metadata and does not scan the database. Heavy CLOB payloads are omitted
from starter templates. Raw array charts/CSV remain available in Explorer.

Results show execution time and row-cap notices, with client-side paging,
sorting and filtering. CSV exports all filtered loaded rows, with quoted
headers and values. Failed runs clear prior results and disable export. Saved
queries keep SQL, binds, row limits and timeout in this browser; older saved
serial-only queries remain readable. Custom SQL's WHERE clauses define its
scope. `MTDS_CUSTOM_QUERY_TIMEOUT_SECS` sets the maximum timeout (default 30s).
Fixture mode explicitly rejects joins, aggregates and multiple filters rather
than returning misleading results; Oracle supports full read-only SQL.


### Latest serial status, chart exports and array cross-plots

The Dashboard table shows up to 500 **distinct serials**, using the newest run
inside the selected family and period. Ties use TESTHEADERID descending.
Deduplication happens before applying the 500-serial limit; older repeats do
not crowd other serials out of the table.

Run charts share identical in-flight queries and cache complete responses for
`MTDS_RUN_CHART_CACHE_SECS` (30 seconds by default). Both latest and explicit
production-context requests use bounded batches; measurement lookups use
already-scoped header IDs and parameter/step IDs to avoid redundant joins.
When a later batch times out, points already fetched are shown with a clear
partial-result notice. Partial results and errors are not cached. Raw CSV and
PNG exports use the loaded chart without repeating the database query; CSV
includes unrounded values, context and the displayed sigma statistics.

Under a step's Array charts tab, choose an X array and Y array, or use sample
index for X. Numeric pairs are matched by sample position. Unequal lengths and
missing values are explicitly reported; paired CSV retains all raw positions,
including blank unmatched values. PNG export captures the displayed chart.

Yield Analysis exports each chart's loaded data as CSV, plus the underlying
test runs for the applied family and period. The raw-run CSV retains repeated
tests and is limited to `MTDS_MAX_ROW_CAP` newest rows. Its response reports
`X-Result-Capped`, and the page shows when narrowing the period is needed for
a complete export. Summary CSV exports use the exact loaded chart snapshot.


Test Data Explorer also shows module/chip genealogy from `TDSMES.d_staging_diode_data`.
The full module serial matches `LOT_NO`; `SERIAL_NUMBER` is the clickable chip serial.
Clicking a chip loads its recorded fields from that same table, scoped to both the
module and chip. `MODULE_SERIAL_NUMBER` is retained as a source field; it is not
used as a substitute for `LOT_NO`. Queries run only after Search or chip selection
and are limited by `MTDS_MAX_ROW_CAP` and the Explorer query timeout. This MES
source has no product-family column; it is always queried by the exact module.

Expanding an operation loads any `TESTHEADERMISC_V` records with that exact
`TESTHEADERID`, within the configured product families. Operation information
appears above its steps only when records exist. Description/value pairs are shown
as description/value pairs, and duplicate view rows are removed. These
optional queries fail independently, so step and measurement browsing still works
if either additional source is unavailable. Fixture mode includes the two sample
sheets from `TDS_SAMPLE_DATA.xlsx`.

Yield Analysis supports an optional exact part-number filter alongside product
family and duration. Leave it blank for all part numbers. This is a typed field
with no database lookup; the selection applies to every chart, chart-data CSV,
and raw-run CSV export.

Yield Analysis raw CSV exports have no row-count cap. All matching test runs
are exported with the applied family, part number and datetime filters. Oracle
uses a single query and fetches in batches; CSV is written to a temporary file
before downloading, avoiding an unbounded in-memory result and preventing
successful-looking partial files if the database query fails. Large exports may
take longer; database call timeouts and available disk space still apply.

Explorer run charts have no fixed point-count ceiling. Custom datetime duration
queries return all matching points; All data points queries use the configured
recent search horizon. Number of data points still supports a chosen latest-N
count (500 by default), without the interactive grid row cap. Date-window and
query-time limits still apply, and partial results are labeled. Large chart
lines can be simplified for rendering; sigma statistics and raw CSV use all
returned points. Uncapped results bypass the short-lived response cache.

Run-chart queries have an editable **Timeout (seconds)** input. Choose a longer
budget and click Plot to retry a slow query without changing the server settings.
The default is `MTDS_EXPLORER_RUN_TIMEOUT_SECS` (60); the selectable maximum is
`MTDS_EXPLORER_RUN_MAX_TIMEOUT_SECS` (300). Explicit environment settings override
the defaults. Timeout errors show the selected budget and retry guidance; partial
results remain labeled. The selection persists while opening other measurements. Refreshing a chart
clears the previous plot and statistics, so a failed query cannot leave stale
results displayed under newly selected filters.


Offline / internal-network deployment
-------------------------------------
Charts and all page assets are served by LITEVIEW itself. The checked-in
`app/static/vendor/` directory contains Chart.js, its bundled date-fns time
adapter, Hammer.js, the zoom plugin, license notices, and an integrity manifest.
The app uses installed system fonts. Client browsers and the application server
need no internet connection to load charts, zoom/pan, or export PNG/CSV files.
Oracle and any attachment/image shares must still be reachable on your internal
network; `MTDS_DATA_BACKEND=fixture` is available for a database-free demo.

Redeploy the updated application including `app/static/vendor/`, restart the
service, then hard-refresh the browser (Ctrl+F5). Built Python packages include
the vendor assets too. Do not copy only templates or application Python files.
The Windows production launcher does not attempt an online pip installation.

For a new machine without Python dependencies, prepare an offline wheelhouse
on a connected machine with the same Windows architecture and Python version:

```powershell
python -m pip download --only-binary=:all: -r requirements.txt -d wheelhouse
```

Copy the project and `wheelhouse` to the deployment machine. With Python already
installed, create a virtual environment and install without contacting PyPI:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-index --find-links=wheelhouse -r requirements.txt
.\serve.bat
```

Maintainers can regenerate the pinned browser assets on a connected development
machine with `python tools/vendor_frontend.py`. It verifies the npm archive
integrity and records SHA-256 hashes of the installed asset/license files.
Deployment never needs to run that script.
