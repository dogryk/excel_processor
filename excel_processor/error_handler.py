"""Handle a failed input file: rename to err_<name> and write err_<name>.txt."""

import traceback
from datetime import datetime, timezone
from pathlib import Path

from excel_processor.logging_setup import get_logger

logger = get_logger()


def fail_file(
    src_path: Path,
    *,
    reason: str,
    field_errors: dict[str, str] | None = None,
    exception: BaseException | None = None,
) -> tuple[Path, Path]:
    """Move ``src_path`` to ``err_<name>.<ext>`` next to itself and write a
    sibling ``err_<name>.txt`` containing the reason and any traceback.

    Returns ``(renamed_path, log_txt_path)``. Both paths are always returned
    even on os errors — partial cleanup is logged but not raised.
    """
    err_xls = src_path.with_name("err_" + src_path.name)
    err_txt = err_xls.with_suffix(".txt")

    # Rename even if the .txt write fails — we want the file out of the input dir.
    try:
        src_path.rename(err_xls)
    except OSError as exc:
        logger.error(f"err_rename_failed: src={src_path} dst={err_xls} reason={exc}")

    lines = [
        f"file:    {src_path.name}",
        f"failed_at: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"reason:  {reason}",
    ]
    if field_errors:
        lines.append("")
        lines.append("Per-field errors:")
        for fc, msg in field_errors.items():
            lines.append(f"  {fc}: {msg}")
    if exception is not None:
        lines.append("")
        lines.append("Traceback:")
        lines.append("".join(traceback.format_exception(type(exception), exception, exception.__traceback__)).rstrip())

    try:
        err_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError as exc:
        logger.error(f"err_log_write_failed: path={err_txt} reason={exc}")

    return err_xls, err_txt
