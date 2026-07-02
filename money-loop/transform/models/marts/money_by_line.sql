-- The same leaks broken down by production line, for the line leads.
select 'giveaway' as category, cast(line as varchar) as line, amount_gbp from {{ ref('cost_giveaway') }}
union all
select 'downtime', cast(line as varchar), amount_gbp from {{ ref('cost_downtime') }}
union all
select 'overtime', cast(line as varchar), amount_gbp from {{ ref('cost_overtime') }}
union all
select 'waste', cast(line as varchar), sum(amount_gbp) from {{ ref('cost_waste') }} group by 1, 2
