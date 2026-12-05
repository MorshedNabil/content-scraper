"""Excel (.xlsx) export service for scraped contact records."""

from __future__ import annotations

import io
import re
import urllib.parse
from typing import Any, Mapping, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

HEADER_TITLES = ("Name", "Email", "Phone", "Source")
HEADER_FILL = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
HEADER_FONT = Font(bold=True, color="F8FAFC")


def _safe_cell_text(value: Any) -> str:
    """Convert value to a safe text string without triggering Excel formula evaluation."""
    text = str(value or "").strip()
    if text.startswith(("=", "\t", "\r")):
        return f"'{text}"
    return text


def build_export_filename(target_url: str = "") -> str:
    """Build a clean .xlsx download filename from the scraped target URL."""
    hostname = urllib.parse.urlsplit(target_url).hostname or ""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", hostname).strip("_")
    if slug:
        return f"contacts_{slug}.xlsx"
    return "contacts.xlsx"


def build_contacts_excel(
    contacts: Sequence[Mapping[str, Any]],
    target_url: str = "",
) -> bytes:
    """Generate an Excel (.xlsx) workbook in memory from extracted contact rows."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Contacts"
    sheet.freeze_panes = "A2"

    sheet.append(list(HEADER_TITLES))
    for col_idx in range(1, len(HEADER_TITLES) + 1):
        cell = sheet.cell(row=1, column=col_idx)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="left", vertical="center")

    col_widths = [len(title) for title in HEADER_TITLES]

    for row_idx, contact in enumerate(contacts, start=2):
        name = _safe_cell_text(contact.get("name") or "N/A")
        email = _safe_cell_text(contact.get("email") or "N/A")
        phone = _safe_cell_text(contact.get("phone") or "N/A")

        raw_sources = contact.get("sources") or []
        if isinstance(raw_sources, str):
            sources_text = _safe_cell_text(raw_sources)
        else:
            sources_text = _safe_cell_text(", ".join(str(s) for s in raw_sources if s))
        if not sources_text:
            sources_text = "N/A"

        row_values = (name, email, phone, sources_text)
        for col_idx, val in enumerate(row_values, start=1):
            cell = sheet.cell(row=row_idx, column=col_idx, value=val)
            cell.number_format = "@"
            cell.alignment = Alignment(vertical="top", wrap_text=(col_idx == 4))
            col_widths[col_idx - 1] = max(col_widths[col_idx - 1], len(val))

    for col_idx, width in enumerate(col_widths, start=1):
        sheet.column_dimensions[get_column_letter(col_idx)].width = min(max(width + 4, 14), 60)

    if target_url:
        meta_sheet = workbook.create_sheet(title="Info")
        meta_sheet.append(["Target URL", _safe_cell_text(target_url)])
        meta_sheet.append(["Total Contacts", len(contacts)])
        meta_sheet.column_dimensions["A"].width = 18
        meta_sheet.column_dimensions["B"].width = 55

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
