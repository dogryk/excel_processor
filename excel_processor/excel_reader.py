"""openpyxl wrapper — read values for a list of fields from a workbook.

Mirrors Stage 1's ``read_workbook_fields`` so the same mapping JSON yields
identical extraction results in both stages.
"""

import re
from typing import Any

import openpyxl
from openpyxl.utils.cell import (
    column_index_from_string,
    coordinate_from_string,
    range_boundaries,
)

from excel_processor.schemas import FieldModel

_NEWLINE_RE = re.compile(r"[\r\n]+")


def _normalize(v: Any) -> Any:
    if isinstance(v, str):
        return _NEWLINE_RE.sub(" ", v)
    return v


def _apply_date_placeholder(value: Any, value_type: str) -> Any:
    if value_type == "date" and isinstance(value, str) and value.strip().lower() == "mm/yyyy":
        return None
    return value


def _load(file_path: str, *, data_only: bool):
    return openpyxl.load_workbook(file_path, data_only=data_only, read_only=True)


def _read_cell_spec(ws, spec: str) -> list[Any]:
    values: list[Any] = []
    for part in spec.split(","):
        p = part.strip()
        if not p:
            continue
        if ":" in p:
            min_col, min_row, max_col, max_row = range_boundaries(p)
            for row in ws.iter_rows(
                min_row=min_row, max_row=max_row,
                min_col=min_col, max_col=max_col,
                values_only=True,
            ):
                for v in row:
                    values.append(_normalize(v))
        else:
            col_letter, row_num = coordinate_from_string(p)
            col = column_index_from_string(col_letter)
            values.append(_normalize(ws.cell(row=row_num, column=col).value))
    return values


def _collapse(values: list[Any]) -> Any:
    if len(values) == 1:
        return values[0]
    return ", ".join("" if v is None else str(v) for v in values)


def read_workbook_fields(file_path: str, fields: list[FieldModel]) -> dict[str, dict[str, Any]]:
    """Read extracted values for the given fields. Returns
    ``{field_code: {"value": ..., "values": [...], "error": str | None}}``.
    """
    active = [f for f in fields if f.active]
    needs_raw = any(f.raw_cell_value for f in active)
    needs_calc = any(not f.raw_cell_value for f in active)

    wb_raw = _load(file_path, data_only=False) if needs_raw else None
    wb_calc = _load(file_path, data_only=True) if needs_calc else None

    results: dict[str, dict[str, Any]] = {}
    try:
        for field in active:
            wb = wb_raw if field.raw_cell_value else wb_calc
            if wb is None or field.sheet not in wb.sheetnames:
                results[field.field_code] = {
                    "value": None, "values": [],
                    "error": f"Sheet '{field.sheet}' not found",
                }
                continue
            ws = wb[field.sheet]
            try:
                vals = _read_cell_spec(ws, field.cell)
                vals = [_apply_date_placeholder(v, field.value_type) for v in vals]
                results[field.field_code] = {
                    "value": _collapse(vals) if vals else None,
                    "values": vals,
                    "error": None,
                }
            except Exception as exc:
                results[field.field_code] = {"value": None, "values": [], "error": str(exc)}
    finally:
        if wb_raw:
            wb_raw.close()
        if wb_calc:
            wb_calc.close()
    return results


def read_version_cell(file_path: str, sheet: str, cell: str) -> str | None:
    """Read the trimmed string content of a single cell, or None on any error.

    Used by mapping_loader to pick the right template per file.
    """
    if not cell.strip():
        return None
    wb = None
    try:
        wb = _load(file_path, data_only=True)
        target_sheet = sheet.strip() or (wb.sheetnames[0] if wb.sheetnames else "")
        if target_sheet not in wb.sheetnames:
            return None
        ws = wb[target_sheet]
        col_letter, row_num = coordinate_from_string(cell.strip())
        col = column_index_from_string(col_letter)
        raw = ws.cell(row=row_num, column=col).value
        return "" if raw is None else str(raw).strip()
    except Exception:
        return None
    finally:
        if wb is not None:
            wb.close()
