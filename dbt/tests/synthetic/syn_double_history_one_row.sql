-- Golden test (synthetic data only). Planted case: SYN-DOUBLE has two past
-- honours (January and March 2026). In April she must appear exactly once in
-- the rankings, and be ineligible. Before the 2026-12-10 fix she appeared once
-- per past honour.
{{ config(enabled=var('synthetic', false)) }}
select count(*) as rows_found, max(case when repeat_eligible then 1 else 0 end) as any_eligible
from {{ ref('fct_monthly_rankings') }}
where child_id = 'SYN-DOUBLE'
  and cast(score_month as date) = date '2026-04-01'
having count(*) <> 1 or max(case when repeat_eligible then 1 else 0 end) <> 0
