"""Run the money loop end to end: load -> model -> publish -> report.

1. dlt loads the operational tables into warehouse.duckdb (raw schema).
2. dbt builds the cost marts (waste, giveaway, downtime, overtime, summary).
3. The two summary marts are published back into the factory database as
   money_summary and money_by_line, so the governed semantic layer can expose
   them to the agent -- ask "where is the money going" through the gateway.
4. The money tree prints.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
FACTORY_DB = str(HERE.parent / "data" / "demo.db")
WAREHOUSE = str(HERE / "warehouse.duckdb")


def main() -> int:
    print("== 1/4 load (dlt) ==")
    r = subprocess.run([sys.executable, str(HERE / "ingest" / "pipeline.py")])
    if r.returncode:
        return r.returncode

    print("== 2/4 model (dbt) ==")
    env = {**os.environ, "DBT_PROFILES_DIR": str(HERE / "transform"), "MONEY_WAREHOUSE": WAREHOUSE}
    r = subprocess.run(
        [sys.executable, "-m", "dbt.cli.main", "run", "--project-dir", str(HERE / "transform")],
        env=env,
    )
    if r.returncode:
        return r.returncode

    print("== 3/4 publish marts back to the factory db ==")
    con = duckdb.connect(WAREHOUSE, read_only=True)
    out = sqlite3.connect(FACTORY_DB)
    try:
        for table in ("money_summary", "money_by_line"):
            rows = con.execute(f"SELECT * FROM main.{table}").fetchall()
            cols = [d[0] for d in con.description]
            out.execute(f"DROP TABLE IF EXISTS {table}")
            out.execute(f"CREATE TABLE {table} ({', '.join(cols)})")
            out.executemany(
                f"INSERT INTO {table} VALUES ({', '.join('?' * len(cols))})", rows
            )
            print(f"  {table}: {len(rows)} rows -> {FACTORY_DB}")
        out.commit()
    finally:
        con.close()
        out.close()

    print("== 4/4 where the money is going ==")
    con = sqlite3.connect(FACTORY_DB)
    total = 0.0
    for cat, amount, pct in con.execute(
        "SELECT category, amount_gbp, pct_of_revenue FROM money_summary ORDER BY amount_gbp DESC"
    ):
        total += amount
        print(f"  {cat:10} £{amount:>12,.2f}   ({pct:.2f}% of revenue)")
    print(f"  {'TOTAL':10} £{total:>12,.2f}")
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
