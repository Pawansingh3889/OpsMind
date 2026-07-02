select hourly_rate from {{ source('raw', 'staff') }}
