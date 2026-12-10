-- Warns if any child is ranked in the 'Unknown' age bracket.
-- Date of birth is required at registration, so 'Unknown' means a record got
-- through without one. Warn, not error: it is a data quality signal and must
-- not block the pipeline on its own.
{{ config(severity='warn') }}
select child_id, parish, score_month
from {{ ref('fct_monthly_rankings') }}
where age_bracket = 'Unknown'
