"""Write the consolidated CSV for one (template_code, batch) group."""

import csv
import re
from datetime import datetime
from pathlib import Path
from typing import Any


def _safe_filename_part(s: str) -> str:
    """Sanitize for filesystem safety; keep alphanumerics, underscore, dot, dash."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s) or "batch"


def _csv_safe(value: Any) -> str:
    """Stringify and strip newlines so each row stays on one CSV line."""
    if value is None:
        return ""
    return str(value).replace("\n", " ").replace("\r", " ")


def write_consolidated_csv(
    output_dir: Path,
    template_code: str,
    header: list[str],
    rows: list[dict[str, Any]],
    *,
    timestamp: datetime | None = None,
) -> Path:
    """Write one CSV named ``<template_code>_<YYYYMMDD_HHMMSS>.csv``.

    Header is provided externally (the canonical column list). Rows are
    written in insertion order; values for keys missing from a row become "".
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = (timestamp or datetime.now()).strftime("%Y%m%d_%H%M%S")
    path = output_dir / f"{_safe_filename_part(template_code)}_{ts}.csv"

    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter=",")
        writer.writerow(header)
        for row in rows:
            writer.writerow([_csv_safe(row.get(col)) for col in header])

    return path
