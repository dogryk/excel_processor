"""Per-file pipeline: detect template, extract values, validate, return row.

Pure: no filesystem side effects beyond reading the source workbook. The
caller (``runner.run_batch``) decides whether to write the row to a CSV or
hand it to ``error_handler.fail_file``.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from excel_processor.excel_reader import read_workbook_fields
from excel_processor.mapping_loader import MappingBundle, pick_template_for_file
from excel_processor.schemas import TemplateModel
from excel_processor.validation import validate_fields


@dataclass
class FileResult:
    """Outcome for one input file. Exactly one of ``row`` / ``error`` is set."""

    file_path: Path
    template: Optional[TemplateModel]
    row: Optional[dict[str, Any]]            # canonical-keyed values, ready for CSV
    error_reason: str = ""
    field_errors: Optional[dict[str, str]] = None
    exception: Optional[BaseException] = None

    @property
    def ok(self) -> bool:
        return self.row is not None and not self.error_reason


def _build_row(
    template: TemplateModel,
    canonical_field_codes: list[str],
    extracted: dict[str, dict[str, Any]],
    source_filename: str,
) -> dict[str, Any]:
    """Build the canonical-keyed row, with three metadata columns first.

    Mirrors Stage 1's ``_build_final_values`` so single-file and batch outputs
    look the same.
    """
    metadata: dict[str, Any] = {
        "processing_timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "file_name": source_filename,
        "model_version": (template.model_version or template.template_version or "").strip(),
    }
    row: dict[str, Any] = dict(metadata)
    for fc in canonical_field_codes:
        if fc in metadata:
            continue
        raw = extracted.get(fc)
        if raw is None:
            row[fc] = None
        else:
            row[fc] = raw.get("value") if isinstance(raw, dict) else raw
    return row


def process_one_file(
    file_path: Path,
    bundle: MappingBundle,
) -> FileResult:
    """Run the full per-file pipeline. Never raises — packs failures into the
    returned ``FileResult``.
    """
    tmpl, reason = pick_template_for_file(file_path, bundle)
    if tmpl is None:
        return FileResult(file_path=file_path, template=None, row=None, error_reason=reason)

    canonical = bundle.canonicals.get(tmpl.template_code)
    if canonical is None:
        return FileResult(
            file_path=file_path,
            template=tmpl,
            row=None,
            error_reason=f"canonical model for template_code={tmpl.template_code!r} not installed",
        )

    active = [f for f in tmpl.fields if f.active]
    try:
        extracted = read_workbook_fields(str(file_path), active)
    except Exception as exc:
        return FileResult(
            file_path=file_path,
            template=tmpl,
            row=None,
            error_reason=f"workbook read failed: {exc}",
            exception=exc,
        )

    field_errors = validate_fields(active, extracted)
    if field_errors:
        return FileResult(
            file_path=file_path,
            template=tmpl,
            row=None,
            error_reason="validation failed",
            field_errors=field_errors,
        )

    row = _build_row(tmpl, canonical.field_codes, extracted, file_path.name)
    return FileResult(file_path=file_path, template=tmpl, row=row)


def header_for_template(canonical_field_codes: list[str]) -> list[str]:
    """Prepend the three metadata columns to the canonical column list,
    de-duplicating in case the canonical accidentally lists one of them.
    """
    meta = ["processing_timestamp", "file_name", "model_version"]
    seen = set(meta)
    out = list(meta)
    for fc in canonical_field_codes:
        if fc not in seen:
            seen.add(fc)
            out.append(fc)
    return out
