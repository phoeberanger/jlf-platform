{#
  Cross-engine SQL helpers.

  The same dbt models run on two engines:
    - Athena (Trino): production, reading S3 Bronze.
    - DuckDB: local runs and CI, reading synthetic Bronze files.

  Each helper dispatches to an engine-specific version. The athena__ versions
  emit exactly the SQL the models used before these helpers existed, so
  production behaviour is unchanged. The duckdb__ versions produce the same
  result on DuckDB.

  Added 2026-12-10. See docs/adr for the decision to support two engines.
#}


{# Parse an ISO 8601 timestamp string such as '2026-02-07T16:00:00+00:00'
   into a timestamp without time zone, in UTC. #}
{% macro jlf_parse_iso_ts(expr) -%}
    {{ return(adapter.dispatch('jlf_parse_iso_ts')(expr)) }}
{%- endmacro %}

{% macro athena__jlf_parse_iso_ts(expr) -%}
    cast(from_iso8601_timestamp({{ expr }}) as timestamp)
{%- endmacro %}

{% macro duckdb__jlf_parse_iso_ts(expr) -%}
    {#- The local profile sets TimeZone to UTC, so this cast yields UTC wall time. -#}
    cast(cast({{ expr }} as timestamptz) as timestamp)
{%- endmacro %}


{# Upper-case hex MD5 of a string. Used to build stable book keys.
   DuckDB's md5() returns lower-case hex, so it is upper-cased to match
   Athena exactly. Keys are then identical on both engines. #}
{% macro jlf_md5_hex(expr) -%}
    {{ return(adapter.dispatch('jlf_md5_hex')(expr)) }}
{%- endmacro %}

{% macro athena__jlf_md5_hex(expr) -%}
    to_hex(md5(to_utf8({{ expr }})))
{%- endmacro %}

{% macro duckdb__jlf_md5_hex(expr) -%}
    upper(md5({{ expr }}))
{%- endmacro %}


{# Full years elapsed between two dates (an age in years).
   TRAP: DuckDB also has date_diff('year', a, b), but it counts calendar year
   boundaries crossed, not full years elapsed. A child born 15 March 2014 is
   11 on 1 March 2026; DuckDB date_diff returns 12. DuckDB date_sub returns the
   full years elapsed, which matches Trino's date_diff. #}
{% macro jlf_years_between(start_date, end_date) -%}
    {{ return(adapter.dispatch('jlf_years_between')(start_date, end_date)) }}
{%- endmacro %}

{% macro athena__jlf_years_between(start_date, end_date) -%}
    date_diff('year', {{ start_date }}, {{ end_date }})
{%- endmacro %}

{% macro duckdb__jlf_years_between(start_date, end_date) -%}
    date_sub('year', {{ start_date }}, {{ end_date }})
{%- endmacro %}


{# Add a whole number of months to a date and return a date. #}
{% macro jlf_add_months(date_expr, months) -%}
    {{ return(adapter.dispatch('jlf_add_months')(date_expr, months)) }}
{%- endmacro %}

{% macro athena__jlf_add_months(date_expr, months) -%}
    date_add('month', {{ months }}, {{ date_expr }})
{%- endmacro %}

{% macro duckdb__jlf_add_months(date_expr, months) -%}
    cast({{ date_expr }} + to_months({{ months }}) as date)
{%- endmacro %}


{# The date N days before the reference date, as a 'YYYY-MM-DD' string.
   The reference date is current_date, unless the var anomaly_as_of is set.
   Production never sets the var, so production behaviour is unchanged.
   Synthetic runs set it to the last date in the synthetic data, so that
   date-relative checks (such as SILENCE) can be tested on historical data. #}
{% macro jlf_date_str_days_before(days) -%}
    {{ return(adapter.dispatch('jlf_date_str_days_before')(days)) }}
{%- endmacro %}

{% macro athena__jlf_date_str_days_before(days) -%}
    {%- set as_of = var('anomaly_as_of', none) -%}
    {%- set ref_date = "date '" ~ as_of ~ "'" if as_of else 'current_date' -%}
    cast(date_format(date_add('day', -{{ days }}, {{ ref_date }}), '%Y-%m-%d') as varchar)
{%- endmacro %}

{% macro duckdb__jlf_date_str_days_before(days) -%}
    {%- set as_of = var('anomaly_as_of', none) -%}
    {%- set ref_date = "date '" ~ as_of ~ "'" if as_of else 'current_date' -%}
    strftime(cast({{ ref_date }} - {{ days }} as date), '%Y-%m-%d')
{%- endmacro %}


{# Current timestamp as a 'YYYY-MM-DD HH:MM:SS' string. #}
{% macro jlf_now_str() -%}
    {{ return(adapter.dispatch('jlf_now_str')()) }}
{%- endmacro %}

{% macro athena__jlf_now_str() -%}
    cast(date_format(now(), '%Y-%m-%d %H:%i:%s') as varchar)
{%- endmacro %}

{% macro duckdb__jlf_now_str() -%}
    strftime(now(), '%Y-%m-%d %H:%M:%S')
{%- endmacro %}
