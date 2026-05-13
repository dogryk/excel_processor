"""Per-cell type validation. Mirrors Stage 1's rules so a value valid there
is valid here too.
"""

import datetime as _dt
import re
from typing import Any

from excel_processor.schemas import FieldModel

_NUMBER_RE = re.compile(r"^-?(\d{1,3}(,\d{3})*|\d+)(\.\d+)?$")
_DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y", "%d/%m/%Y")


def _is_empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v == "")


def _validate_one(field: FieldModel, value: Any) -> str | None:
    if _is_empty(value):
        return None if field.allow_empty else "value is empty"

    vt = field.value_type.strip().lower()
    if vt == "string":
        return None
    if vt == "number":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return None
        if isinstance(value, str) and _NUMBER_RE.match(value.strip()):
            return None
        return f"not a valid number: {value!r}"
    if vt == "date":
        if isinstance(value, (_dt.datetime, _dt.date)):
            return None
        if isinstance(value, str):
            s = value.strip()
            for fmt in _DATE_FORMATS:
                try:
                    _dt.datetime.strptime(s, fmt)
                    return None
                except ValueError:
                    continue
        return f"not a valid date: {value!r}"
    return None  # unknown value_type: lenient — don't block


def validate_fields(
    fields: list[FieldModel],
    extracted: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Return ``{field_code: error_message}`` for every active field that
    fails validation. Empty dict means all good.
    """
    errors: dict[str, str] = {}
    for field in fields:
        if not field.active:
            continue
        raw = extracted.get(field.field_code, {})
        if raw.get("error"):
            errors[field.field_code] = raw["error"]
            continue
        vals = raw.get("values") or []
        if len(vals) > 1:
            for v in vals:
                msg = _validate_one(field, v)
                if msg:
                    errors[field.field_code] = msg
                    break
        else:
            msg = _validate_one(field, raw.get("value"))
            if msg:
                errors[field.field_code] = msg
    return errors
