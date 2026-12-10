-- Fails if any child appears more than once in the same month's rankings.
-- Catches duplicate rows from joins (fixed 2026-12-10) and children who read
-- at branches in two parishes and would compete in both.
select
    child_id,
    score_month,
    count(*) as row_count
from {{ ref('fct_monthly_rankings') }}
group by 1, 2
having count(*) > 1
