select line_id, shift_date, headcount, overtime_hours
from {{ source('raw', 'prod_shifts') }}
