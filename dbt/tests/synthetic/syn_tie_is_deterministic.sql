-- Golden test (synthetic data only). Planted case: SYN-TIE-A and SYN-TIE-B
-- have identical activity in May 2026, so they tie on score, visit days and
-- books. The final tie-breaker is child_id, so SYN-TIE-A must win every run.
{{ config(enabled=var('synthetic', false)) }}
with tied as (
    select child_id, total_score, visit_days, total_books, parish_rank
    from {{ ref('fct_monthly_rankings') }}
    where child_id in ('SYN-TIE-A', 'SYN-TIE-B')
      and cast(score_month as date) = date '2026-05-01'
)
select 'scores are not tied, so the planted case is broken' as problem
from tied having count(distinct total_score) <> 1 or count(*) <> 2
union all
select 'SYN-TIE-A did not win the tie' as problem
from tied where child_id = 'SYN-TIE-A' and parish_rank <> 1
