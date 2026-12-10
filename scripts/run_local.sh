#!/usr/bin/env bash
# Run the full dbt pipeline locally on synthetic data. No AWS account needed.
#
#   1. Generate a synthetic season in the S3 Bronze layout (tools/synthetic/generate.py)
#   2. Build every model on DuckDB and run every test, including the golden
#      tests in dbt/tests/synthetic/ that check each planted case.
#
# Usage:  scripts/run_local.sh            (from anywhere in the repo)
# Needs:  Python 3.11+, and dbt-core + dbt-duckdb (see README). Uses .venv if present.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DBT="dbt"
[ -x "$ROOT/.venv/bin/dbt" ] && DBT="$ROOT/.venv/bin/dbt"

echo "==> Generating synthetic Bronze data"
python3 "$ROOT/tools/synthetic/generate.py" --out "$ROOT/synthetic_data" > /dev/null
echo "    $(find "$ROOT/synthetic_data/bronze" -type f | wc -l | tr -d ' ') files written"

cd "$ROOT/dbt"
export DBT_PROFILES_DIR="$ROOT/dbt/profiles/local"
export JLF_DUCKDB_PATH="$ROOT/synthetic_data/jlf_local.duckdb"
# Fictional branches, not the real seed. This path MUST be relative to dbt/:
# with an absolute path, dbt writes its compiled seed output back over the CSV.
export JLF_SEED_PATH="../synthetic_data/seeds"
rm -f "$JLF_DUCKDB_PATH"   # start from an empty database every run

VARS="{\"synthetic\": true, \"anomaly_as_of\": \"2026-06-30\", \"bronze_path\": \"$ROOT/synthetic_data/bronze\"}"

echo "==> Installing dbt packages"
"$DBT" deps --quiet

echo "==> Building models and running all tests on DuckDB"
"$DBT" build --vars "$VARS"
