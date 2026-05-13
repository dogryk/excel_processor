"""Example Airflow DAG for the Stage 2 Excel processor.

Drop this file into your Airflow ``dags/`` folder. The package
``excel_processor`` must be importable in the worker's Python environment —
see AIRFLOW_DEPLOYMENT.md §3 for installation details.
"""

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
    max_active_runs=1,                  # one DAG run at a time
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
        max_active_tis_per_dag=1,       # one task instance at a time
    )
