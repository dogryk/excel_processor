# Stage 2 — Airflow Deployment Runbook

This document describes how to deploy and operate `excel_processor` (Excel → CSV
batch processor) as an Airflow-scheduled task.

> **State note**: this describes the target service produced by the agreed
> Stage 2 redesign. It assumes `excel_processor.run_batch` and the
> `excel_processor.mappings` CLI exist. Until those land, sections below
> still describe the intended deployment shape.

---

## 1. How the service works (60 seconds)

The service has **no daemon and no HTTP surface**. It is a single function:

```python
from excel_processor import run_batch

result = run_batch(
    input_dir="/data/input_excel",
    output_dir="/data/output_csv",
    mappings_dir="/opt/excel_processor/mappings",
)
# {"groups": [{"template_code": "<template_code>", "csv_path": "...", "rows": 12}],
#  "ok_count": 12, "err_count": 1, "tick_id": "..."}
```

What one call does:

1. Loads every `mappings/*.json` and `mappings/models/*.json` (canonical column
   list per `template_code`). Hot-reloads if `mappings/` mtime changed.
2. Globs `*.xlsx` / `*.xlsm` from `input_dir` (sorted, deterministic).
3. For each file, opens it, reads the configured `version_cell`, and matches
   against installed templates by `model_version`. No match → file fails.
4. For matched files, reads each active field's cell, validates the value
   against `value_type` (`string` / `number` / `date`). Any failure → file
   fails.
5. Successful files are **grouped by `template_code`**. For each group, one
   consolidated CSV is written to `output_dir` named
   `<template_code>_<YYYYMMDD_HHMMSS>.csv`. Header = canonical field codes for
   that template (with `processing_timestamp`, `file_name`, `model_version`
   first); one row per file.
6. On success, the source `.xlsx` is **deleted** from `input_dir`.
7. On failure, the source is renamed `err_<original_name>.<ext>` (extension
   preserved) and an `err_<original_name>.txt` is written next to it with the
   reason and full traceback.

The function is idempotent per-file (each input is touched once and either
removed or renamed). Concurrency safety is handled by Airflow + a lockfile
(see §6).

---

## 2. Prerequisites

| | Requirement |
|---|---|
| Python | 3.11+ |
| Airflow | 2.7+ (any executor: Local / Celery / Kubernetes) |
| OS | Linux (tested), macOS (dev only) |
| Filesystem | Read/write on `input_dir`, `output_dir`, `mappings_dir` from the worker that runs the task |
| Network | None. Service is offline. |

**Python deps** (final list):
```
openpyxl
pydantic
pyyaml
```
That's it. No `openai`, `fastapi`, `uvicorn`, `watchdog`, `requests`.

---

## 3. Install on the Airflow server

```bash
# 1. Get the code onto the worker(s)
sudo mkdir -p /opt/excel_processor
sudo git clone <repo-url> /opt/excel_processor
# or rsync from a release tarball

# 2. Create an isolated venv
python3.11 -m venv /opt/excel_processor/.venv
/opt/excel_processor/.venv/bin/pip install -r /opt/excel_processor/requirements.txt

# 3. Make the package importable from Airflow's Python path
#    Option A (recommended) — install editable into Airflow's venv:
sudo -u airflow /home/airflow/airflow-venv/bin/pip install -e /opt/excel_processor
#    Option B — extend PYTHONPATH for the airflow user:
echo 'export PYTHONPATH=/opt/excel_processor:$PYTHONPATH' | sudo tee -a /home/airflow/.bashrc

# 4. Create runtime directories with airflow ownership
sudo install -d -o airflow -g airflow /data/input_excel /data/output_csv \
                                        /opt/excel_processor/mappings/models \
                                        /opt/excel_processor/logs
```

If you run Airflow on Kubernetes, bake the package + its three deps into the
worker image instead of step 3.

---

## 4. Install mappings

Mappings are **static files**. The Stage 1 UI exports a bundle; an operator
moves the bundle to the server; the CLI installs it atomically.

**On Stage 1 (laptop)**: open Excel2db → Templates → click **Export bundle**
for the template_code you want. You get a single zip:
`<template_code>_bundle_<datetime>.zip` containing every `<template_code>_*.json` + the
canonical `models/<template_code>.json`.

**Transport**: `scp`, S3, shared mount, USB — whatever your ops allow.

**On Stage 2 (server)**:

```bash
# As the airflow user, ideally
sudo -u airflow /opt/excel_processor/.venv/bin/python \
    -m excel_processor.mappings_cli install /tmp/<template_code>_bundle_20260429_143000.zip
```

The CLI:
1. Unzips into a temp dir.
2. Validates every JSON against the Pydantic schema.
3. Checks each per-version mapping references the canonical model present in
   the bundle (template_code consistency).
4. Atomically swaps the bundle's contents into `mappings/`. On any failure,
   exits non-zero and leaves the previous `mappings/` untouched.

The next Airflow tick will pick up the new mappings via mtime check — **no
DAG restart needed**.

To inspect what's installed:
```
python -m excel_processor.mappings_cli list
```

To remove a template_code entirely:
```
python -m excel_processor.mappings_cli remove <template_code>
```

---

## 5. The DAG

Create `excel_to_csv_dag.py` in your Airflow `dags/` folder:

```python
from datetime import datetime, timedelta
from airflow import DAG
from airflow.operators.python import PythonOperator
from excel_processor import run_batch

default_args = {
    "owner": "data-platform",
    "retries": 1,
    "retry_delay": timedelta(minutes=2),
    "execution_timeout": timedelta(minutes=30),
}

with DAG(
    dag_id="excel_to_csv_batch",
    description="Stage 2: Excel → consolidated CSV per template_code",
    default_args=default_args,
    start_date=datetime(2026, 4, 29),
    schedule_interval="*/5 * * * *",   # every 5 minutes
    catchup=False,                      # never backfill missed ticks
    max_active_runs=1,                  # ① one DAG run at a time
    tags=["excel", "stage-2"],
) as dag:

    process = PythonOperator(
        task_id="run_batch",
        python_callable=run_batch,
        op_kwargs={
            "input_dir":    "/data/input_excel",
            "output_dir":   "/data/output_csv",
            "mappings_dir": "/opt/excel_processor/mappings",
        },
        max_active_tis_per_dag=1,       # ② one task instance at a time
    )
```

### Why those three flags

| Flag | Effect |
|---|---|
| `max_active_runs=1` | If the previous DAG run is still executing when the next schedule fires, Airflow **does not start a parallel run**. The new run is queued (or skipped, depending on `catchup`). This is the canonical Airflow "no overlapping batches" pattern. |
| `catchup=False` | Airflow will **not try to backfill** missed schedule windows when the DAG is enabled or after a long downtime. You want this — a stale tick from 3 hours ago has no business processing today's files. |
| `max_active_tis_per_dag=1` | Belt-and-braces at the task level, in case someone clones the DAG or another DAG calls the same task. Guarantees at most one `run_batch` task instance runs across the whole Airflow scheduler at any moment. |

### Belt-and-braces lockfile

Even with the flags above, `run_batch` itself acquires a non-blocking
`fcntl.flock` on `<output_dir>/.batch.lock` at start. If the lock is already
held it logs `skip: previous run still in progress` and returns
`{"status": "skipped"}` — the Airflow task ends green, no retry. This catches:
- Manual `python -m excel_processor` invocations during a real Airflow run.
- Misconfiguration drift if someone disables `max_active_runs`.

Stale-lock risk is zero: `flock` releases automatically when the holding
process exits, even on crash.

### Schedule cadence

Recommended starting point: **every 5 minutes** (`*/5 * * * *`). The cost of a
batch with no input files is one mappings reload (~10 ms) + one `glob`. Bump
to `*/1 * * * *` if business needs sub-2-minute latency, or to
`schedule_interval=None` and trigger manually for ad-hoc batches.

---

## 6. Configuration

All knobs are env vars first, with `settings.yaml` as a fallback. Both are
optional — defaults work out of the box.

| Env var | Default | Meaning |
|---|---|---|
| `EX_INPUT_DIR` | `/data/input_excel` | Where to scan |
| `EX_OUTPUT_DIR` | `/data/output_csv` | Where consolidated CSVs land |
| `EX_MAPPINGS_DIR` | `/opt/excel_processor/mappings` | Mappings folder |
| `EX_IGNORE_RECENT_SECONDS` | `5` | Skip files modified in the last N seconds (avoids reading partial uploads) |
| `EX_LOG_LEVEL` | `INFO` | Standard Python log levels |
| `EX_LOG_FILE` | `/opt/excel_processor/logs/app.log` | Rotating file log path |

Pass overrides via Airflow `op_kwargs` if you don't want to mutate worker env:

```python
op_kwargs={
    "input_dir": "{{ var.value.excel_input_dir }}",     # use Airflow Variables
    "output_dir": "/data/output_csv",
    "mappings_dir": "/opt/excel_processor/mappings",
    "ignore_recent_seconds": 10,
}
```

---

## 7. Operations

### Logs

- **Airflow UI**: stdout from `run_batch` is captured into the task log,
  one line per processed file with `tick_id=<uuid>` for tracing.
- **On-disk file**: `/opt/excel_processor/logs/app.log`, rotated at 10 MB
  with 5 backups. Use this for cross-tick searches that exceed Airflow's
  retention window.

Anatomy of a tick in the log:

```
2026-04-29 14:30:00 INFO  batch_start: input_dir=/data/input_excel file_count=8 tick_id=a1b2…
2026-04-29 14:30:00 INFO  file_processed: name=RBI_Q1.xlsx template_code=<template_code> model_version=vJun24 status=ok
2026-04-29 14:30:01 INFO  file_processed: name=BadFile.xlsx status=err reason=version_cell_no_match err_path=err_BadFile.xlsx
2026-04-29 14:30:02 INFO  csv_written: template_code=<template_code> path=/data/output_csv/<template_code>_20260429_143002.csv rows=7
2026-04-29 14:30:02 INFO  batch_end:   tick_id=a1b2… ok=7 failed=1 duration_ms=2103
```

### Inspecting a failed file

```bash
ls /data/input_excel/err_*
cat /data/input_excel/err_BadFile.txt   # full traceback + reason
```

The `err_*.xlsx` and `err_*.txt` are co-located with the failed input. The
short reason is also in the Airflow log line above.

### Reprocessing a file after fixing

```bash
mv /data/input_excel/err_BadFile.xlsx /data/input_excel/BadFile.xlsx
rm  /data/input_excel/err_BadFile.txt
# next tick picks it up
```

### Updating mappings without DAG downtime

1. Build the bundle on Stage 1.
2. `scp` to server.
3. `python -m excel_processor.mappings_cli install <bundle.zip>`.
4. Done. Next tick reads the new mappings (mtime detection).

### Forcing a manual run

Trigger the DAG from the Airflow UI (`Trigger DAG`) or:
```bash
airflow dags trigger excel_to_csv_batch
```

Or run outside Airflow for debugging (lockfile still applies):
```bash
sudo -u airflow /opt/excel_processor/.venv/bin/python \
    -m excel_processor --input /data/input_excel \
                       --output /data/output_csv \
                       --mappings /opt/excel_processor/mappings
```

---

## 8. Monitoring

Recommended alerts (whatever monitoring stack you use):

| Signal | Threshold | Why |
|---|---|---|
| Airflow task `run_batch` failed | any | Code bug or unreachable filesystem |
| `err_count` > 0 in log | per tick | Bad input or drifted mapping; needs human eye |
| `input_dir` file count | > 200 sustained | Pipeline backed up, increase cadence |
| Mappings dir mtime | > 30 days | Mapping freshness — either confirm OK or chase Stage 1 |

`run_batch` returns a result dict pushed to XCom; you can build downstream
sensor / alert tasks off it without parsing logs:

```python
def alert_if_errors(**ctx):
    result = ctx["ti"].xcom_pull(task_ids="run_batch")
    if result.get("err_count", 0) > 0:
        send_slack(f"Excel batch had {result['err_count']} failures")
```

---

## 9. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Task green, but no CSV | Empty `input_dir` or all files filtered by `ignore_recent_seconds` | Wait one tick or lower the threshold |
| All files → `err_*` with `version_cell_no_match` | Mapping bundle for that `template_code` not installed, or `version_cell`/`model_version` drift between Stage 1 and the file | Re-export bundle from Stage 1, install via CLI |
| Task hangs > execution_timeout | Pathological xlsx (huge sheet, broken zip) | Increase `execution_timeout`; add the bad file to a denylist if it recurs |
| `skip: previous run still in progress` in logs every tick | Previous run genuinely stuck OR misconfigured retries | Inspect that run's log; kill the process if it's wedged — lock releases on exit |
| `mappings install` exits non-zero | Bundle schema invalid | Read CLI output; re-export from Stage 1 against the latest schema |
| Files older than ignore window stay in `input_dir` after a successful run | Permissions: airflow user can't `unlink` | `chown -R airflow:airflow /data/input_excel` |

---

## 10. Rollback

To revert to a previous mapping bundle:

```bash
# Bundles are not auto-archived — keep your own copies
python -m excel_processor.mappings_cli install /backups/<template_code>_bundle_20260415_080000.zip
```

To disable the pipeline without removing it:
```bash
airflow dags pause excel_to_csv_batch
```

To uninstall:
```bash
airflow dags delete excel_to_csv_batch
sudo rm -rf /opt/excel_processor
# /data/input_excel and /data/output_csv intentionally left in place
```
