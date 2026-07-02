select id, name, category, unit_cost_per_kg, sell_price_per_kg
from {{ source('raw', 'products') }}
