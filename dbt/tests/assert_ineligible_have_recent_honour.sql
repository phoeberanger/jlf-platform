-- Fails if a child is marked ineligible without an honour in the
-- three months before that score month.
-- Catches eligibility logic that blocks children for too long (fixed 2026-12-10).
with honours as (
    select distinct
        cast(child_id as varchar) as child_id,
        cast(score_month as date) as honoree_month
    from {{ source('bronze', 'monthly_honorees') }}
)
select
    r.child_id,
    r.score_month
from {{ ref('fct_monthly_rankings') }} r
where r.repeat_eligible = false
  and not exists (
      select 1
      from honours h
      where h.child_id = cast(r.child_id as varchar)
        and h.honoree_month between
                {{ jlf_add_months('cast(r.score_month as date)', -3) }}
            and {{ jlf_add_months('cast(r.score_month as date)', -1) }}
  )
