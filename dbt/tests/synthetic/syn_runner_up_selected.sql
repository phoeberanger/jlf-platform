-- Golden test (synthetic data only). Planted case: while SYN-REPEAT is
-- ineligible (March to May), the eligible runner-up SYN-RUNNERUP must hold
-- rank 1. In February and June SYN-REPEAT is eligible and must hold rank 1.
-- Before the 2026-12-10 fix, March to May produced no honouree for this group.
{{ config(enabled=var('synthetic', false)) }}
with expected as (
    select * from (values
        ('2026-02-01', 'SYN-REPEAT'),
        ('2026-03-01', 'SYN-RUNNERUP'),
        ('2026-04-01', 'SYN-RUNNERUP'),
        ('2026-05-01', 'SYN-RUNNERUP'),
        ('2026-06-01', 'SYN-REPEAT')
    ) as t(month, winner)
),
rank1 as (
    select cast(cast(r.score_month as date) as varchar) as month, r.child_id
    from {{ ref('fct_monthly_rankings') }} r
    where r.parish_rank = 1
      and r.repeat_eligible
      and (r.parish, r.age_bracket, r.score_month) in (
          select parish, age_bracket, score_month
          from {{ ref('fct_monthly_rankings') }}
          where child_id = 'SYN-REPEAT')
)
select e.month, e.winner as expected, r.child_id as actual
from expected e
left join rank1 r on r.month = e.month
where r.child_id is null or r.child_id <> e.winner
