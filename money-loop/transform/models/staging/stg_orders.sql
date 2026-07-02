select quantity_kg, price_per_kg, order_date from {{ source('raw', 'orders') }}
