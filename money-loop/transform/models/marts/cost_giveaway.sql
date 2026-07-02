-- Giveaway is product sold by weight but packed heavy: kg above label weight,
-- priced at the average sell price. Assumption documented: the run-level tables
-- have no price and no join path to the priced product master (a real data gap
-- found during discovery), so an average sell price stands in per kg.
with price as (
    select avg(sell_price_per_kg) as sell_per_kg from {{ ref('stg_products') }}
)
select
    r.prod_line as line,
    round(sum(t.giveaway_kg), 1) as giveaway_kg,
    round(sum(t.giveaway_kg) * max(price.sell_per_kg), 2) as amount_gbp
from {{ ref('stg_run_totals') }} t
join {{ ref('stg_runs') }} r on t.run_number = r.run_number
cross join price
group by 1
