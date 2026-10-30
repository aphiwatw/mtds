"""SQL safety layer.

The database account is read-only, but defense-in-depth requires the app to
*also* reject anything that is not a single ``SELECT`` statement. This module
is the gatekeeper for the Custom Query page.

Strategy (whitelist, not blacklist):
  1. Strip SQL comments (``--`` line comments and ``/* */`` block comments) so
     they can't be used to smuggle a second statement or hide keywords.
  2. Reject statement stacking: at most one statement, no ``;`` other than an
     optional trailing one.
  3. Require the first significant token to be ``SELECT`` (or ``WITH ... SELECT``).
  4. Reject any DML/DDL/DCL/TCL keyword appearing as a *bareword token*
     (so a column literally named ``update_time`` is fine, but ``UPDATE`` is not).
  5. Reject multi-statement PL/SQL blocks (``BEGIN``/``DECLARE``).

The validator never executes anything; it returns a normalized statement or
raises :class:`SqlValidationError`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


class SqlValidationError(ValueError):
    """Raised when a user-supplied statement fails SELECT-only validation."""


# Keywords that must never appear as standalone tokens in a read-only query.
_FORBIDDEN_KEYWORDS = {
    # DML
    "INSERT", "UPDATE", "DELETE", "MERGE", "UPSERT",
    # DDL
    "CREATE", "ALTER", "DROP", "TRUNCATE", "RENAME", "COMMENT",
    # DCL / TCL
    "GRANT", "REVOKE", "COMMIT", "ROLLBACK", "SAVEPOINT", "SET",
    # PL/SQL & procedural
    "BEGIN", "DECLARE", "CALL", "EXEC", "EXECUTE", "MERGE",
    # Oracle-specific dangers
    "PRAGMA", "FLASHBACK", "PURGE", "LOCK", "ANALYZE", "AUDIT", "NOAUDIT",
    # Functions that can have side effects / file access
    "DBMS_", "UTL_",
}

# Tokenize into words, numbers, strings, operators. String/quoted literals are
# captured whole so that forbidden words *inside* a literal don't trip us up.
_TOKEN_RE = re.compile(
    r"""
      '(?:[^']|'')*'          # single-quoted string (with '' escapes)
    | "(?:[^"]|"")*"          # double-quoted identifier
    | [A-Za-z_][A-Za-z0-9_$#]*  # identifier / keyword
    | :[A-Za-z_][A-Za-z0-9_]*   # bind parameter
    | \d+(?:\.\d+)?             # number
    | \S                        # any single other char (punctuation/operator)
    """,
    re.VERBOSE,
)


def strip_comments(sql: str) -> str:
    """Remove ``--`` line comments and ``/* */`` block comments.

    Quoted string literals are preserved verbatim so a ``--`` inside a string
    is not mistaken for a comment.
    """
    out = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        # Single-quoted string literal -> copy whole, honoring '' escapes.
        if ch == "'":
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        out.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        # Double-quoted identifier -> copy whole.
        if ch == '"':
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        # Line comment.
        if ch == "-" and nxt == "-":
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
            continue
        # Block comment.
        if ch == "/" and nxt == "*":
            i += 2
            while i < n and not (sql[i] == "*" and i + 1 < n and sql[i + 1] == "/"):
                i += 1
            i += 2
            out.append(" ")
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _significant_tokens(sql: str):
    return _TOKEN_RE.findall(sql)


@dataclass
class ValidatedQuery:
    sql: str            # normalized statement, comments stripped, no trailing ;
    is_with: bool       # True if it begins with WITH (CTE)


def validate_select(sql: str) -> ValidatedQuery:
    """Validate that *sql* is a single read-only SELECT statement.

    Returns a :class:`ValidatedQuery`. Raises :class:`SqlValidationError`
    otherwise. The returned SQL has comments stripped and no trailing semicolon;
    callers are responsible for applying row caps / pagination.
    """
    if not sql or not sql.strip():
        raise SqlValidationError("Query is empty.")

    cleaned = strip_comments(sql).strip()
    if not cleaned:
        raise SqlValidationError("Query contains only comments.")

    # Disallow statement stacking. Allow exactly one optional trailing ';'.
    body = cleaned[:-1].rstrip() if cleaned.endswith(";") else cleaned
    if ";" in _TOKEN_RE.findall(body):
        raise SqlValidationError(
            "Multiple statements are not allowed; remove the ';' separators."
        )

    tokens = _significant_tokens(body)
    if not tokens:
        raise SqlValidationError("No SQL tokens found.")

    first = tokens[0].upper()
    is_with = first == "WITH"
    if first not in {"SELECT", "WITH"}:
        raise SqlValidationError(
            f"Only SELECT queries are permitted (statement starts with '{tokens[0]}')."
        )

    # A WITH clause must ultimately drive a SELECT (no INSERT ... WITH etc.).
    upper_tokens = [t.upper() for t in tokens]
    if is_with and "SELECT" not in upper_tokens:
        raise SqlValidationError("WITH clause must contain a SELECT.")

    # Reject forbidden keywords appearing as standalone tokens. Quoted
    # identifiers (start with " ) and string literals (start with ' ) are
    # exempt because they're data, not keywords.
    for tok in tokens:
        if tok[:1] in ("'", '"'):
            continue
        up = tok.upper()
        if up in _FORBIDDEN_KEYWORDS:
            raise SqlValidationError(
                f"Disallowed keyword '{tok}' — this app is read-only (SELECT only)."
            )
        # Prefix families like DBMS_, UTL_.
        for fam in ("DBMS_", "UTL_"):
            if up.startswith(fam):
                raise SqlValidationError(
                    f"Disallowed package reference '{tok}'."
                )

    return ValidatedQuery(sql=body, is_with=is_with)


def is_select_only(sql: str) -> bool:
    """Convenience boolean wrapper around :func:`validate_select`."""
    try:
        validate_select(sql)
        return True
    except SqlValidationError:
        return False


class QueryExecutionError(ValueError):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


def named_bind_names(sql):
    """Named binds outside comments and quoted literals, case-insensitive."""
    tokens = _TOKEN_RE.findall(strip_comments(sql))
    names = []
    for index, token in enumerate(tokens):
        if token == ":" and index + 1 < len(tokens) and tokens[index + 1].isdigit():
            raise SqlValidationError("Use named binds such as :sn instead of positional binds.")
        if token.startswith(":") and len(token) > 1:
            name = token[1:].lower()
            if name not in names:
                names.append(name)
    return names
