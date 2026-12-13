"""Download any list as CSV, Excel (.xlsx) or a tabular PDF.

A list view mixes in ``ExportMixin`` and names its columns. ``?export=csv|xlsx|pdf`` on the same URL then returns the
*whole* filtered list (not just the current page) in that format. Because the export runs through the same view, it
uses the same permission checks, company isolation and filters as the page itself.

Spreadsheet safety: a text cell that starts with ``=``, ``+``, ``-``, ``@`` or a tab is prefixed with an apostrophe so
Excel never runs it as a formula."""
import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable, Optional, Union

from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils import timezone

EXPORT_MAX_ROWS = 20000
FORMATS = {"csv": "CSV", "xlsx": "Excel (.xlsx)", "pdf": "PDF"}
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


@dataclass(frozen=True)
class Column:
    header: str
    getter: Union[str, Callable[[Any], Any]]
    kind: str = "text"          # text, id, date, money, number, bool

    def value(self, obj):
        if callable(self.getter):
            return self.getter(obj)
        value = obj
        for part in self.getter.split("."):
            if value is None:
                return None
            value = getattr(value, part, None)
            if callable(value):
                value = value()
        return value


def col(header, getter, kind="text"):
    return Column(header, getter, kind)


def id_col():
    """The leading ID column: the full id in CSV and Excel, the short form in the PDF."""
    return Column("ID", "pk", "id")


def short_id(value):
    return str(value).replace("-", "")[:8].upper() if value else ""


def safe_text(value):
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_START) else text


def _plain(column, value, *, pdf=False):
    """A value as plain text for CSV and PDF."""
    if value is None:
        return ""
    if column.kind == "id":
        return short_id(value) if pdf else str(value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        return timezone.localtime(value).strftime("%d %b %Y %H:%M") if timezone.is_aware(value) else value.strftime("%d %b %Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d %b %Y")
    if isinstance(value, Decimal) or column.kind == "money":
        try:
            return f"{Decimal(value):.2f}"
        except Exception:
            return str(value)
    return str(value)


def _filter_summary(params):
    skip = {"export", "page", "sort"}
    return [f"{key.replace('_', ' ')}: {value}" for key, value in params.items() if value and key not in skip]


def _stamp():
    return timezone.localtime().strftime("%Y%m%d-%H%M")


def _csv(columns, rows, filename):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([c.header for c in columns])
    for row in rows:
        writer.writerow([safe_text(_plain(c, c.value(row))) for c in columns])
    # utf-8 with a BOM so Excel opens names and symbols correctly.
    response = HttpResponse(("﻿" + buffer.getvalue()).encode("utf-8"), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}.csv"'
    return response


def _xlsx(columns, rows, filename, title):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = (re.sub(r"[\[\]:*?/\\]", " ", title) or "Export")[:31]
    sheet.append([c.header for c in columns])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1E293B")
        cell.alignment = Alignment(vertical="center")
    widths = [len(c.header) + 2 for c in columns]
    for row in rows:
        out = []
        for index, column in enumerate(columns):
            value = column.value(row)
            if column.kind == "id":
                value = str(value) if value is not None else ""
            elif isinstance(value, datetime):
                value = timezone.make_naive(value) if timezone.is_aware(value) else value
            elif isinstance(value, (Decimal, date, bool, int, float)) or value is None:
                pass
            else:
                value = safe_text(value)
            if isinstance(value, str) and column.kind == "id":
                pass
            out.append(value)
            widths[index] = max(widths[index], min(len(str(value if value is not None else "")) + 2, 48))
        sheet.append(out)
    for index, column in enumerate(columns, start=1):
        letter = get_column_letter(index)
        sheet.column_dimensions[letter].width = widths[index - 1]
        for cell in sheet[letter][1:]:
            if column.kind == "money":
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right")
            elif column.kind == "date":
                cell.number_format = "DD MMM YYYY"
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    buffer = io.BytesIO()
    book.save(buffer)
    response = HttpResponse(buffer.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{filename}.xlsx"'
    return response


def _pdf(columns, rows, filename, title, params, truncated):
    from weasyprint import HTML

    body = [[_plain(c, c.value(r), pdf=True) for c in columns] for r in rows]
    html = render_to_string("exports/table.html", {
        "title": title, "headers": [c.header for c in columns], "right": [c.kind in ("money", "number") for c in columns],
        "rows": body, "count": len(body), "filters": _filter_summary(params), "generated": timezone.localtime(),
        "truncated": truncated, "wide": len(columns) > 8,
    })
    response = HttpResponse(HTML(string=html).write_pdf(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}.pdf"'
    return response


def export_response(fmt, *, title, columns, rows, name, params=None):
    """Build the download. ``rows`` is any iterable of objects; it is capped at ``EXPORT_MAX_ROWS``."""
    rows = list(rows[:EXPORT_MAX_ROWS + 1]) if hasattr(rows, "__getitem__") else list(rows)[:EXPORT_MAX_ROWS + 1]
    truncated = len(rows) > EXPORT_MAX_ROWS
    rows = rows[:EXPORT_MAX_ROWS]
    filename = f"{name}-{_stamp()}"
    if fmt == "csv":
        return _csv(columns, rows, filename)
    if fmt == "xlsx":
        return _xlsx(columns, rows, filename, title)
    return _pdf(columns, rows, filename, title, params or {}, truncated)


def requested_format(request):
    fmt = (request.GET.get("export") or "").lower()
    return fmt if fmt in FORMATS else None


class ExportMixin:
    """For ListViews. Set ``export_columns``, ``export_title`` and ``export_name``. Put it before ListView in the bases."""
    export_columns: list = []
    export_title = "Export"
    export_name = "export"

    def get_export_columns(self):
        return self.export_columns

    def get_export_rows(self):
        return self.get_queryset()

    def get(self, request, *args, **kwargs):
        fmt = requested_format(request)
        if fmt:
            return export_response(fmt, title=self.export_title, columns=self.get_export_columns(),
                                   rows=self.get_export_rows(), name=self.export_name, params=request.GET)
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["export_formats"] = FORMATS
        return context
