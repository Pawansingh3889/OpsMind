select run_number, prod_line, product_code, production_date
from {{ source('raw', 'prod_runs') }}
