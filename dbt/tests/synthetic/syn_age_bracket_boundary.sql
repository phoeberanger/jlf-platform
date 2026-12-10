-- Golden test (synthetic data only). Planted case: SYN-BOUNDARY was born on
-- 15 March 2014. On 1 March 2026 she is 11 (Primary); on 1 April 2026 she is
-- 12 (Secondary). This catches engines that count calendar year boundaries
-- instead of full years: DuckDB date_diff('year') would return 12 for March.
{{ config(enabled=var('synthetic', false)) }}
with expected as (
    select * from (values
        ('2026-03-01', 'Primary'),
        ('2026-04-01', 'Secondary')
    ) as t(month, bracket)
),
actual as (
    select cast(cast(score_month as date) as varchar) as month, age_bracket as bracket
    from {{ ref('fct_monthly_rankings') }}
    where child_id = 'SYN-BOUNDARY'
)
select e.month, e.bracket as expected, a.bracket as actual
from expected e
left join actual a on a.month = e.month
where a.bracket is null or a.bracket <> e.bracket
