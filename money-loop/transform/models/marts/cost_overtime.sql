-- Overtime hours priced at the average hourly rate, per line.
with rate as (
    select avg(hourly_rate) as hourly from {{ ref('stg_staff') }}
)
select
    s.line_id as line,
    round(sum(s.overtime_hours), 1) as overtime_hours,
    round(sum(s.overtime_hours) * max(rate.hourly), 2) as amount_gbp
from {{ ref('stg_shifts') }} s
cross join rate
group by 1
