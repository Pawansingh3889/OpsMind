"""Build the batch genealogy: raw batch -> runs -> despatches, both directions.

The chain the operational tables almost hold: prod_traceability (raw batches,
vessel to intake) links to prod_runs via trace_id, but prod_despatch carries
only a product_code. Step 1 closes that gap by stamping each despatch with the
run it shipped from (latest completed run of that product on or before the
despatch date -- FEFO-consistent). Step 2 flattens the whole chain into one
trace_genealogy table so recall scope is a WHERE clause, not an investigation:

  forward   WHERE batch_code = 'BC-COD-8831'   -> every customer it reached
  backward  WHERE order_number = 'ORD-48446'   -> vessel, catch area, kill date

Step 3 runs the drill and times it. The industry's best brag about a 4-hour
recall; a mart makes it milliseconds.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

FACTORY_DB = str(Path(__file__).resolve().parent.parent / "data" / "demo.db")


def main() -> int:
    con = sqlite3.connect(FACTORY_DB)
    cur = con.cursor()

    print("== 1/3 stamp despatches with their source run ==")
    cols = [r[1] for r in cur.execute("PRAGMA table_info(prod_despatch)")]
    if "run_number" not in cols:
        cur.execute("ALTER TABLE prod_despatch ADD COLUMN run_number TEXT")
    cur.execute(
        """
        UPDATE prod_despatch AS d
        SET run_number = (
            SELECT r.run_number FROM prod_runs r
            WHERE r.product_code = d.product_code
              AND r.production_date <= d.despatch_date
            ORDER BY r.production_date DESC, r.run_number DESC
            LIMIT 1
        )
        """
    )
    n_linked, n_all = cur.execute(
        "SELECT COUNT(run_number), COUNT(*) FROM prod_despatch"
    ).fetchone()
    print(f"  {n_linked}/{n_all} despatches linked to a source run")

    print("== 2/3 build trace_genealogy ==")
    cur.execute("DROP TABLE IF EXISTS trace_genealogy")
    cur.execute(
        """
        CREATE TABLE trace_genealogy AS
        SELECT
            t.batch_code,
            t.supplier,
            t.species,
            t.vessel_name,
            t.catch_area,
            t.landing_date,
            t.use_by_date,
            r.run_number,
            r.production_date,
            r.prod_line,
            r.product_code,
            p.description AS product,
            p.allergens,
            d.despatch_id,
            d.order_number,
            d.customer,
            d.qty_kg AS despatched_kg,
            d.despatch_date,
            d.status AS despatch_status
        FROM prod_traceability t
        JOIN prod_runs r ON r.trace_id = t.trace_id
        JOIN prod_products p ON p.product_code = r.product_code
        LEFT JOIN prod_despatch d ON d.run_number = r.run_number
        """
    )
    cur.execute("DROP VIEW IF EXISTS trace_recall")
    cur.execute(
        "CREATE VIEW trace_recall AS "
        "SELECT * FROM trace_genealogy WHERE despatch_id IS NOT NULL"
    )
    n = cur.execute("SELECT COUNT(*) FROM trace_genealogy").fetchone()[0]
    shipped = cur.execute(
        "SELECT COUNT(*) FROM trace_genealogy WHERE despatch_id IS NOT NULL"
    ).fetchone()[0]
    con.commit()
    print(f"  {n} genealogy rows ({shipped} reached a customer)")

    print("== 3/3 recall drill ==")
    batch = cur.execute(
        """
        SELECT batch_code FROM trace_genealogy
        WHERE despatch_id IS NOT NULL
        GROUP BY batch_code ORDER BY COUNT(DISTINCT customer) DESC LIMIT 1
        """
    ).fetchone()[0]
    t0 = time.perf_counter()
    rows = cur.execute(
        """
        SELECT customer, COUNT(DISTINCT order_number) AS orders,
               SUM(despatched_kg) AS kg, MAX(despatch_date) AS last_despatch
        FROM trace_genealogy
        WHERE batch_code = ? AND despatch_id IS NOT NULL
        GROUP BY customer ORDER BY kg DESC
        """,
        (batch,),
    ).fetchall()
    elapsed_ms = (time.perf_counter() - t0) * 1000
    src = cur.execute(
        "SELECT supplier, vessel_name, catch_area FROM trace_genealogy WHERE batch_code = ? LIMIT 1",
        (batch,),
    ).fetchone()
    print(f"  batch {batch}  ({src[0]}, vessel {src[1] or 'n/a'}, {src[2]})")
    total = 0.0
    for customer, orders, kg, last in rows:
        total += kg or 0
        print(f"    {customer:14} {orders} orders  {kg:>7.1f} kg  last despatch {last}")
    print(f"  recall scope: {len(rows)} customers, {total:,.1f} kg, resolved in {elapsed_ms:.1f} ms")
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
