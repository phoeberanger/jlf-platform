{{
  config(
    materialized='table',
    format='parquet',
    s3_data_dir='s3://jlf-data-silver-dev/dbt/marts/',
    partitioned_by=['partition_dt']
  )
}}

-- Fixed 2026-12-10: books now come only from the winning checkout event per
-- session, the same event fact_sessions keeps (latest checked_out_at, then
-- highest event_id). Before, a session with two checkout events (for example a
-- redelivered event with a new event_id) had its books counted twice, which
-- inflated total_books and the volume score. Found by the synthetic data run.
with ranked_events as (
    select
        *,
        row_number() over (
            partition by session_id
            order by checked_out_at desc, event_id desc
        ) as rn
    from {{ ref('stg_checkout_events') }}
),
sessions as (
    select *
    from ranked_events
    where rn = 1
      and books is not null
),
exploded as (
    select
        s.session_id,
        s.child_id,
        s.branch_id,
        s.checked_out_at,
        s.is_auto_checkout,
        s.partition_dt,
        -- MD5 is engine-specific; the macro emits the original Athena SQL on Athena.
        {{ jlf_md5_hex("lower(coalesce(nullif(trim(b.book_title), ''), 'unknown'))") }} as book_key,
        b.notes as notes
    from sessions s
    cross join unnest(s.books) as t(b)
    where nullif(trim(b.book_title), '') is not null
)
select
    session_id,
    child_id,
    branch_id,
    book_key,
    notes,
    checked_out_at,
    is_auto_checkout,
    partition_dt
from exploded
