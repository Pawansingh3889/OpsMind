-- Waste priced at what the material cost us: waste_kg x unit cost, per product and line.
select
    pr.name as product,
    p.line_number as line,
    round(sum(p.waste_kg), 1) as waste_kg,
    round(sum(p.waste_kg * pr.unit_cost_per_kg), 2) as amount_gbp
from {{ ref('stg_production') }} p
join {{ ref('stg_products') }} pr on p.product_id = pr.id
group by 1, 2
