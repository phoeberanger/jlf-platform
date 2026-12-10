-- Golden test (synthetic data only). Each anomaly signal has one planted case,
-- and the background data is built to trigger none. Returns a row for each
-- expected flag that is missing and for each flag that should not exist.
--   SPIKE:               one branch logs 12 sessions on 2026-04-15
--   SILENCE:             one branch goes silent from 2026-06-21
--   CHILD_CONCENTRATION: SYN-CONC has 3 of 5 sessions at a branch on 2026-05-12
{{ config(enabled=var('synthetic', false)) }}
with f as (select * from {{ ref('rpt_anomaly_detection') }})
select 'missing SPIKE on 2026-04-15' as problem
where not exists (select 1 from f where flag_type = 'SPIKE' and partition_dt = '2026-04-15')
union all
select 'unexpected SPIKE on ' || partition_dt from f
where flag_type = 'SPIKE' and partition_dt <> '2026-04-15'
union all
select 'missing SILENCE in the final week' as problem
where not exists (select 1 from f where flag_type = 'SILENCE')
union all
select 'SILENCE flagged at more than one branch' as problem
where (select count(distinct branch_id) from f where flag_type = 'SILENCE') > 1
union all
select 'missing CHILD_CONCENTRATION for SYN-CONC' as problem
where not exists (select 1 from f where flag_type = 'CHILD_CONCENTRATION' and top_child_id = 'SYN-CONC')
union all
select 'unexpected CHILD_CONCENTRATION for ' || top_child_id from f
where flag_type = 'CHILD_CONCENTRATION' and top_child_id <> 'SYN-CONC'
