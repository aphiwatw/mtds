"""Export helpers: build CSV and XLSX byte streams from row dicts.

Respects the provided column order/selection. Null-safe and datetime-safe.
"""
from __future__ import annotations

import csv
import datetime
import io


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.isoformat()
    return v


def to_csv(rows: list[dict], columns: list[str]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(columns)
    for r in rows:
        writer.writerow([_fmt(r.get(c)) for c in columns])
    return buf.getvalue().encode("utf-8-sig")  # BOM for Excel friendliness


def csv_chunks(rows, columns, batch_size=1000):
    """Encode an iterable in bounded batches, with a single Excel-friendly BOM."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(columns)
    yield b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")
    buf.seek(0)
    buf.truncate(0)
    for index, row in enumerate(rows, 1):
        writer.writerow([_fmt(row.get(column)) for column in columns])
        if index % batch_size == 0:
            yield buf.getvalue().encode("utf-8")
            buf.seek(0)
            buf.truncate(0)
    if buf.tell():
        yield buf.getvalue().encode("utf-8")


def to_xlsx(rows: list[dict], columns: list[str], sheet_name: str = "Data") -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = (sheet_name or "Data")[:31]
    header_fill = PatternFill("solid", fgColor="1B3A6B")
    header_font = Font(bold=True, color="FFFFFF")
    ws.append(columns)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
    for r in rows:
        ws.append([_fmt(r.get(c)) for c in columns])
    # Reasonable column widths.
    for i, col in enumerate(columns, start=1):
        width = max(len(str(col)) + 2, 12)
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = min(width, 40)
    ws.freeze_panes = "A2"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
