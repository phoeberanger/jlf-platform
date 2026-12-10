-- Golden test (synthetic data only). Planted case: SYN-REPEAT was an honouree
-- in February and has the top score in her group every month after.
-- Expected: ineligible in March, April and May (within 3 months of the honour),
-- eligible again in June. Returns a row for every month that differs.
{{ config(enabled=var('synthetic', false)) }}
with expected as (
    select * from (values
        ('2026-02-01', true),
        ('2026-03-01', false),
        ('2026-04-01', false),
        ('2026-05-01', false),
        ('2026-06-01', true)
    ) as t(month, eligible)
),
actual as (
    select cast(cast(score_month as date) as varchar) as month, repeat_eligible as eligible
    from {{ ref('fct_monthly_rankings') }}
    where child_id = 'SYN-REPEAT'
)
select e.month, e.eligible as expected, a.eligible as actual
from expected e
left join actual a on a.month = e.month
where a.eligible is null or a.eligible <> e.eligible
