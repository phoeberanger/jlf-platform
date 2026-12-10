-- Fails if a parish, age bracket and month has at least one eligible child
-- but rank 1 went to an ineligible child.
-- Without this guarantee the generator selects nobody for that group (fixed 2026-12-10).
select
    parish,
    age_bracket,
    score_month
from {{ ref('fct_monthly_rankings') }}
group by 1, 2, 3
having max(case when repeat_eligible then 1 else 0 end) = 1
   and max(case when parish_rank = 1 and repeat_eligible then 1 else 0 end) = 0
