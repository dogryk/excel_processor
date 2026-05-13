"""Top-level batch entry point. Airflow's PythonOperator calls run_batch()."""

import fcntl
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from excel_processor.config import load_settings
from excel_processor.csv_writer import write_consolidated_csv
from excel_processor.error_handler import fail_file
from excel_processor.logging_setup import configure_logging, get_logger
from excel_processor.mapping_loader import get_cached_bundle
from excel_processor.pipeline import FileResult, header_for_template, process_one_file

EXCEL_EXTS = (".xlsx", ".xlsm")
LOCK_NAME = ".batch.lock"


def _is_excel(p: Path) -> bool:
    return p.suffix.lower() in EXCEL_EXTS


def _too_recent(p: Path, ignore_recent_seconds: int) -> bool:
    if ignore_recent_seconds <= 0:
        return False
    try:
        return (time.time() - p.stat().st_mtime) < ignore_recent_seconds
    except OSError:
        return True  # if we can't stat, treat as in-flight


def _scan_inputs(input_dir: Path, ignore_recent_seconds: int) -> list[Path]:
    if not input_dir.exists():
        return []
    files = [
        p for p in sorted(input_dir.iterdir())
        if p.is_file()
        and _is_excel(p)
        and not p.name.lower().startswith("err_")
        and not _too_recent(p, ignore_recent_seconds)
    ]
    return files


def run_batch(
    input_dir: str | Path | None = None,
    output_dir: str | Path | None = None,
    mappings_dir: str | Path | None = None,
    ignore_recent_seconds: int | None = None,
    log_level: str | None = None,
    log_file: str | Path | None = None,
) -> dict[str, Any]:
    """Process every Excel file currently in ``input_dir``. Idempotent and
    safe to call from Airflow on a schedule.

    Returns a dict suitable for XCom:
        {
          "tick_id": str,
          "status": "ran" | "skipped",
          "groups": [{"template_code": str, "csv_path": str, "rows": int}, ...],
          "ok_count": int,
          "err_count": int,
          "duration_ms": int,
        }
    """
    settings = load_settings(
        input_dir=input_dir, output_dir=output_dir, mappings_dir=mappings_dir,
        ignore_recent_seconds=ignore_recent_seconds,
        log_level=log_level, log_file=log_file,
    )
    logger = configure_logging(level=settings.log_level, log_file=settings.log_file)

    tick_id = uuid.uuid4().hex[:12]
    started = time.monotonic()

    settings.output_dir.mkdir(parents=True, exist_ok=True)
    settings.input_dir.mkdir(parents=True, exist_ok=True)

    # ── Lockfile (belt-and-braces alongside Airflow's max_active_runs=1) ──
    lock_path = settings.output_dir / LOCK_NAME
    lock_fp = open(lock_path, "w")
    try:
        try:
            fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logger.info(f"skip: previous run still in progress tick_id={tick_id}")
            lock_fp.close()
            return {"tick_id": tick_id, "status": "skipped", "groups": [],
                    "ok_count": 0, "err_count": 0, "duration_ms": 0}

        bundle = get_cached_bundle(settings.mappings_dir)
        files = _scan_inputs(settings.input_dir, settings.ignore_recent_seconds)
        logger.info(
            f"batch_start: input_dir={settings.input_dir} file_count={len(files)} "
            f"tick_id={tick_id}"
        )

        # ── Per-file: extract, validate, collect ──
        ok_results: list[FileResult] = []
        err_count = 0
        for path in files:
            result = process_one_file(path, bundle)
            if result.ok:
                tcode = result.template.template_code if result.template else "?"
                mver = (result.template.model_version or result.template.template_version) if result.template else "?"
                logger.info(
                    f"file_processed: name={path.name} template_code={tcode} "
                    f"model_version={mver} status=ok"
                )
                ok_results.append(result)
            else:
                err_count += 1
                err_xls, _ = fail_file(
                    path,
                    reason=result.error_reason,
                    field_errors=result.field_errors,
                    exception=result.exception,
                )
                short = result.error_reason.split("\n")[0][:160]
                logger.info(
                    f"file_processed: name={path.name} status=err "
                    f"reason={short!r} err_path={err_xls.name}"
                )

        # ── Group successes by template_code, write one CSV per group ──
        groups: dict[str, list[FileResult]] = {}
        for r in ok_results:
            assert r.template is not None  # ok implies template
            groups.setdefault(r.template.template_code, []).append(r)

        group_summaries: list[dict[str, Any]] = []
        ts = datetime.now()
        for tcode, results in groups.items():
            canonical = bundle.canonicals.get(tcode)
            if canonical is None:
                # Defensive: pipeline already guards against this, but keep belt-and-braces.
                logger.error(f"csv_skip: template_code={tcode} reason=canonical_missing")
                for r in results:
                    fail_file(r.file_path, reason=f"canonical model for {tcode} not installed")
                    err_count += 1
                continue
            header = header_for_template(canonical.field_codes)
            rows = [r.row for r in results if r.row is not None]
            csv_path = write_consolidated_csv(
                settings.output_dir, tcode, header, rows, timestamp=ts,
            )
            logger.info(
                f"csv_written: template_code={tcode} path={csv_path} rows={len(rows)}"
            )
            group_summaries.append({
                "template_code": tcode,
                "csv_path": str(csv_path),
                "rows": len(rows),
            })

            # ── Cleanup successfully-processed inputs ──
            for r in results:
                try:
                    r.file_path.unlink()
                except OSError as exc:
                    logger.warning(f"cleanup_failed: name={r.file_path.name} reason={exc}")

        duration_ms = int((time.monotonic() - started) * 1000)
        ok_count = sum(g["rows"] for g in group_summaries)
        logger.info(
            f"batch_end: tick_id={tick_id} ok={ok_count} failed={err_count} "
            f"duration_ms={duration_ms}"
        )

        return {
            "tick_id": tick_id,
            "status": "ran",
            "groups": group_summaries,
            "ok_count": ok_count,
            "err_count": err_count,
            "duration_ms": duration_ms,
        }
    finally:
        try:
            fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        lock_fp.close()
