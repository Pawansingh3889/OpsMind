select id, product_id, batch_code, date, raw_input_kg, finished_output_kg,
       waste_kg, yield_pct, line_number
from {{ source('raw', 'production') }}
