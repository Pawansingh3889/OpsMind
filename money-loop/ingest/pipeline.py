"""Load the operational tables that carry money signals into a DuckDB warehouse.

Source is the factory database (here the demo SQLite; against the real ERP this
becomes a connection string and the same incremental pattern). Eight tables,
read-only, loaded via dlt into the `raw` schema of money-loop/warehouse.duckdb.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import dlt

HERE = Path(__file__).resolve().parent.parent
SOURCE_DB = str(HERE.parent / "data" / "demo.db")
WAREHOUSE = str(HERE / "warehouse.duckdb")

TABLES = [
    "production", "products", "waste_log", "orders", "staff",
    "prod_runs", "prod_run_totals", "prod_shifts",
]


def _rows(table: str):
    conn = sqlite3.connect(SOURCE_DB)
    conn.row_factory = sqlite3.Row
    try:
        for row in conn.execute(f"SELECT * FROM {table}"):  # table names from TABLES only
            yield dict(row)
    finally:
        conn.close()


def run() -> None:
    pipeline = dlt.pipeline(
        pipeline_name="money_loop",
        destination=dlt.destinations.duckdb(WAREHOUSE),
        dataset_name="raw",
    )
    resources = [
        dlt.resource(_rows(t), name=t, write_disposition="replace") for t in TABLES
    ]
    info = pipeline.run(resources)
    print(info)


if __name__ == "__main__":
    run()
