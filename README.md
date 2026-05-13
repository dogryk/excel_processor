# excel_processor

## What this is

Stage 2 of a two-repo Excel data extraction pipeline. This repo (`excel_processor`)
is an **Airflow-driven batch processor**: every scheduled tick it scans an
input folder, extracts each Excel file according to its detected mapping,
validates per-cell types, and writes one consolidated CSV per
`template_code`. There is no daemon, no HTTP service, and no OpenAI in the
loop.

Stage 1 is [Excel2db](https://github.com/hardex/Excel2db) — a FastAPI editor
where mapping rules live. Stage 1 emits a **bundle zip** that this repo
installs via CLI.

## Public entrypoint

```python
from excel_processor import run_batch

result = run_batch(
    input_dir="/data/input_excel",
    output_dir="/data/output_csv",
    mappings_dir="/opt/excel_processor/mappings",
)
```

Pure function; safe to call from `PythonOperator`. See
`airflow_dag_example.py` for a working DAG and `AIRFLOW_DEPLOYMENT.md` for
the full operations runbook.

## Local commands

```bash
# Setup
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# One-shot batch (same code path as Airflow uses)
python -m excel_processor --input ./input_excel \
                          --output ./output_csv \
                          --mappings ./excel_processor/mappings

# Mapping bundle CLI
python -m excel_processor.mappings_cli install <bundle.zip>
python -m excel_processor.mappings_cli list
python -m excel_processor.mappings_cli remove <template_code>

# Quick import check
python -c "from excel_processor import run_batch; print('OK')"
```

## Module map

```
excel_processor/
  __init__.py              # exposes run_batch
  __main__.py              # python -m excel_processor → cli.main
  cli.py                   # argparse for the local one-shot batch
  mappings_cli.py          # zip bundle install/list/remove
  runner.py                # run_batch — top-level orchestrator + fcntl lock
  pipeline.py              # process_one_file — pure per-file pipeline
  mapping_loader.py        # load_bundle, MappingCache (mtime hot-reload),
                           # pick_template_for_file (version_cell match)
  excel_reader.py          # openpyxl wrapper (read_workbook_fields, read_version_cell)
  validation.py            # per-cell type checks (string / number / date)
  csv_writer.py            # write_consolidated_csv
  error_handler.py         # fail_file → rename to err_<name> + write err_<name>.txt
  schemas.py               # Pydantic: TemplateModel, FieldModel, CanonicalModel
  config.py                # load_settings — env > yaml > defaults
  config/settings.yaml     # default values
  logging_setup.py         # named logger 'excel_processor', stdout + rotating file
  mappings/                # installed templates + models/<template_code>.json
```

## Mapping schema

The on-disk JSON in `excel_processor/mappings/` is **byte-identical** to
Stage 1's `mappings/`:
- `<template_code>_<template_version>.json` — `TemplateModel` (flat fields,
  with `field_code` carrying a sheet prefix like `pl_`, `inputs_`,
  `intro_`).
- `models/<template_code>.json` — `CanonicalModel` (the canonical column
  list, defines the CSV header order).

The `ai_prompt` field on `FieldModel` is preserved for forward-compat with
Stage 1 but Stage 2 ignores it.

## Data flow per tick

1. `runner.run_batch` acquires `<output_dir>/.batch.lock` (`fcntl.flock`,
   non-blocking). If held → log `skip: previous run still in progress`,
   return `{"status": "skipped"}`.
2. `mapping_loader.get_cached_bundle` returns the cached bundle, reloading
   only if `mappings_dir` mtime changed.
3. Glob `*.xlsx` / `*.xlsm` from `input_dir`, sorted, skipping
   `err_*` files and any modified within `ignore_recent_seconds`.
4. Per file: `pipeline.process_one_file`
   - `pick_template_for_file` reads the file's `version_cell` and matches
     against installed templates by `model_version` (or `template_version`
     if blank).
   - `read_workbook_fields` extracts active fields.
   - `validation.validate_fields` runs type checks.
   - On success → row keyed by canonical field codes (with metadata cols
     `processing_timestamp`, `file_name`, `model_version` first).
   - On failure → `FileResult` with `error_reason` + `field_errors`.
5. Group successes by `template_code`. Per group:
   - `csv_writer.write_consolidated_csv` writes
     `<template_code>_<YYYYMMDD_HHMMSS>.csv` to `output_dir`.
   - On success, source file is `unlink`-ed.
6. Per failure: `error_handler.fail_file` renames `name.xlsx` →
   `err_name.xlsx` and writes a sibling `err_name.txt` with reason +
   field errors + traceback (if any).

`run_batch` returns a dict suitable for XCom:
`{tick_id, status, groups, ok_count, err_count, duration_ms}`.

## Configuration

Resolution order (first hit wins):
1. Explicit kwargs to `run_batch(...)` / CLI flags.
2. Env vars: `EX_INPUT_DIR`, `EX_OUTPUT_DIR`, `EX_MAPPINGS_DIR`,
   `EX_IGNORE_RECENT_SECONDS`, `EX_LOG_LEVEL`, `EX_LOG_FILE`.
3. `excel_processor/config/settings.yaml`.
4. Hard-coded defaults in `config.py`.

## Logging

Single named logger `excel_processor` with stdout + rotating file
(10 MB × 5 backups by default). Format mirrors Stage 1
(`%(asctime)s %(levelname)s %(message)s`). Per-tick log lines:

```
batch_start:    input_dir=… file_count=N tick_id=<uuid>
file_processed: name=… template_code=… model_version=… status=ok
file_processed: name=… status=err reason=… err_path=err_…
csv_written:    template_code=… path=… rows=N
batch_end:      tick_id=<uuid> ok=… failed=… duration_ms=…
```

Full tracebacks live in `err_<name>.txt`, not the main log.

## Dependencies

Three runtime packages:
- `openpyxl` — Excel I/O
- `pydantic` — schema validation
- `PyYAML` — settings.yaml parsing

No `openai`, `fastapi`, `uvicorn`, `watchdog`, `requests`, `httpx`. Don't
add them back without a clear reason.

## Stage 1 ↔ Stage 2 mapping transfer

Stage 1 has an **Export bundle** button on `/templates` that produces
`<template_code>_bundle_<datetime>.zip`. Operator transports it
(scp / S3 / shared mount). Stage 2 admin runs:

```
python -m excel_processor.mappings_cli install <bundle.zip>
```

The CLI validates schema, checks the canonical is present, and atomically
swaps the new contents into `mappings/`. The next Airflow tick picks up
the change via mtime (no DAG restart needed).

## Don't

- Don't add a daemon / `while True:` loop. Airflow is the scheduler.
- Don't reach across to Stage 1 over HTTP. The two services are
  intentionally decoupled.
- Don't put the mapping schema in a `shared/` package. Stage 2 carries its
  own copy in `schemas.py`; Stage 1 is the source of truth, Stage 2 just
  consumes the JSON it produces.
