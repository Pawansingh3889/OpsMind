select run_number, giveaway_kg, downtime_mins, reject_count
from {{ source('raw', 'prod_run_totals') }}
