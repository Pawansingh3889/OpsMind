-- Where the money is going: one row per leak, with revenue for scale.
with leaks as (
    select 'waste' as category, sum(amount_gbp) as amount_gbp from {{ ref('cost_waste') }}
    union all
    select 'giveaway', sum(amount_gbp) from {{ ref('cost_giveaway') }}
    union all
    select 'downtime', sum(amount_gbp) from {{ ref('cost_downtime') }}
    union all
    select 'overtime', sum(amount_gbp) from {{ ref('cost_overtime') }}
),
rev as (
    select sum(quantity_kg * price_per_kg) as revenue from {{ ref('stg_orders') }}
)
select
    l.category,
    round(l.amount_gbp, 2) as amount_gbp,
    round(100.0 * l.amount_gbp / r.revenue, 2) as pct_of_revenue
from leaks l cross join rev r
order by l.amount_gbp desc
