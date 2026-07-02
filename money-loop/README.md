# money-loop: where the money is going

A cost lens over the factory database. Operational events (waste, giveaway,
downtime, overtime) are extracted, priced in GBP, and published back so the
governed agent can answer "where is the money going?" with an audited,
role-checked query.

## The loop

1. **Load** — `ingest/pipeline.py` (dlt) pulls the eight operational tables
   read-only into `warehouse.duckdb`. Against the real ERP this is a
   connection-string change and an incremental load, not a rewrite.
2. **Model** — `transform/` (dbt-duckdb) builds the cost marts:
   - `cost_waste` — waste_kg x unit cost, per product and line
   - `cost_giveaway` — kg packed above label weight x sell price
   - `cost_downtime` — downtime minutes x crew size x hourly rate
   - `cost_overtime` — overtime hours x hourly rate
   - `money_summary` / `money_by_line` — the rollups, with % of revenue
3. **Publish** — the two rollups are written back into the factory db, where
   the governed semantic layer (`../governed/semantic.yaml`) exposes them as
   the `money_leak_total` and `money_leak_by_line` metrics.
4. **Ask** — through the governance gateway, any permitted role gets the
   money tree in plain English; a viewer gets a policy denial.

## Run it

```powershell
# uses the data-loop venv (dlt + dbt-duckdb + duckdb)
C:\Users\pawan\work\data-loop-demo\.venv\Scripts\python.exe run.py
```

## Documented assumptions

- Giveaway is priced at the average sell price: discovery found no join path
  between the run-level tables and the priced product master (a real data
  gap worth fixing at the source).
- Downtime is priced as the average crew for that line standing idle at the
  average hourly rate.
- The demo data is synthetic, so the magnitudes are illustrative; the shapes
  and the pipeline are the point.
