-- Downtime priced as the crew standing still: minutes x average crew size on
-- that line x the average hourly rate.
with rate as (
    select avg(hourly_rate) as hourly from {{ ref('stg_staff') }}
),
crew as (
    select line_id, avg(headcount) as heads from {{ ref('stg_shifts') }} group by 1
)
select
    r.prod_line as line,
    round(sum(t.downtime_mins), 0) as downtime_mins,
    round(sum(t.downtime_mins) / 60.0 * max(crew.heads) * max(rate.hourly), 2) as amount_gbp
from {{ ref('stg_run_totals') }} t
join {{ ref('stg_runs') }} r on t.run_number = r.run_number
join crew on crew.line_id = r.prod_line
cross join rate
group by 1
