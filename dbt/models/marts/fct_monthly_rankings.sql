{{ config(materialized='table',
          format='parquet',
          s3_data_dir='s3://jlf-data-gold-dev/dbt/marts/',
          partitioned_by=['score_month']) }}

-- Ranks children within parish, age bracket and month, for monthly honouree selection.
--
-- Fixed 2026-12-10. The previous version had four faults:
--   1. Eligibility used a window partitioned by child_id only, so one honour
--      made the child ineligible in every month, not only the next three.
--   2. The join to prior_honorees returned one row per past honour, so a child
--      honoured twice appeared twice in the same ranking and could hold rank 1 and 2.
--   3. Ties on total_score were broken arbitrarily, so a re-run could pick a
--      different honouree from the same data.
--   4. Ranking ignored eligibility. When the top child was ineligible, the generator
--      (parish_rank = 1 AND repeat_eligible) found no honouree for that group.
-- The fix decides eligibility first (one row per child per month), then ranks
-- eligible children above ineligible ones, with deterministic tie-breakers.
--
-- Age and month arithmetic use cross-engine macros (macros/cross_engine.sql).
-- On Athena they emit the same SQL as before.

with scores as (
    select * from {{ ref('fct_monthly_scores') }}
),

bracketed as (
    select
        s.*,
        case
            when cast(date_of_birth as date) is null then 'Unknown'
            when {{ jlf_years_between('cast(date_of_birth as date)',
                                      "cast(date_trunc('month', score_month) as date)") }} < 6 then null
            when {{ jlf_years_between('cast(date_of_birth as date)',
                                      "cast(date_trunc('month', score_month) as date)") }} <= 11 then 'Primary'
            else 'Secondary'
        end as age_bracket
    from scores s
),

prior_honorees as (
    -- Reads from live S3 source written by approver Lambda on each approval.
    -- Replaces static monthly_honorees_history seed to ensure repeat-prevention
    -- reflects actual honoree history without manual CSV updates.
    -- DISTINCT guards against the same approval being written twice.
    select distinct
        cast(child_id as varchar) as child_id,
        cast(score_month as date) as honoree_month
    from {{ source('bronze', 'monthly_honorees') }}
),

eligibility as (
    -- Exactly one row per child per score month.
    -- A child is ineligible if they were an honouree in any of the
    -- three months before this score month (months -3 to -1).
    select
        b.child_id,
        b.score_month,
        count(h.child_id) = 0 as repeat_eligible
    from (select distinct child_id, score_month from bracketed) b
    left join prior_honorees h
        on  h.child_id = cast(b.child_id as varchar)
        and h.honoree_month between
                {{ jlf_add_months('cast(b.score_month as date)', -3) }}
            and {{ jlf_add_months('cast(b.score_month as date)', -1) }}
    group by b.child_id, b.score_month
),

ranked as (
    select
        b.child_id,
        b.parish,
        b.date_of_birth,
        b.age_bracket,
        b.score_month,
        b.visit_days,
        b.total_sessions,
        b.total_books,
        b.genre_count,
        b.consistency_score,
        b.volume_score,
        b.diversity_score,
        b.completeness_score,
        b.total_score,
        e.repeat_eligible,

        -- Eligible children rank above ineligible ones, so rank 1 is always
        -- the best eligible child when one exists. Tie-breakers make the
        -- result deterministic: same data, same honouree, every run.
        row_number() over (
            partition by b.parish, b.age_bracket, b.score_month
            order by
                case when e.repeat_eligible then 0 else 1 end,
                b.total_score desc,
                b.visit_days desc,
                b.total_books desc,
                b.child_id
        ) as parish_rank

    from bracketed b
    join eligibility e
        on  e.child_id = b.child_id
        and e.score_month = b.score_month
    where b.age_bracket is not null
)

select
    child_id,
    parish,
    date_of_birth,
    age_bracket,
    visit_days,
    total_sessions,
    total_books,
    genre_count,
    consistency_score,
    volume_score,
    diversity_score,
    completeness_score,
    total_score,
    parish_rank,
    repeat_eligible,
    score_month
from ranked
