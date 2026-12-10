import json
import os
import boto3
import psycopg2
from datetime import datetime, timezone

sfn_client = boto3.client('stepfunctions')
s3_client = boto3.client('s3')

DB_HOST = os.environ['DB_HOST']
DB_NAME = os.environ['DB_NAME']
DB_USER = os.environ['DB_USER']
DB_PASSWORD = os.environ['DB_PASSWORD']
BRONZE_BUCKET = os.environ.get('BRONZE_BUCKET', 'jlf-data-bronze-dev')

def lambda_handler(event, context):
    """
    Step 2 of monthly honoree workflow.
    Called after human approval.
    - Inserts approved honorees into monthly_honorees PostgreSQL table
    - Dual-writes each honoree to S3 (s3://jlf-data-bronze-dev/monthly_honorees/)
      so dbt can read live honoree history for repeat-prevention logic
      instead of relying on a static seed file
    """

    honorees = event.get('honorees', [])
    score_month = event.get('score_month')
    approved_by = event.get('approved_by', 'manual')

    if not honorees:
        return {'status': 'nothing_to_insert'}

    conn = psycopg2.connect(
        host=DB_HOST,
        database=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD
    )
    cursor = conn.cursor()

    inserted = 0
    s3_written = 0

    for h in honorees:
        # Insert into PostgreSQL (authoritative operational record)
        cursor.execute("""
            INSERT INTO monthly_honorees
                (child_id, parish, month, total_score)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT DO NOTHING
        """, (
            h['child_id'],
            h['parish'],
            score_month,
            h['total_score']
        ))
        inserted += 1

        # Dual-write to S3 so dbt can query live honoree history via Athena
        # One file per honoree per month — idempotent, safe to re-run
        s3_key = f"monthly_honorees/{h['child_id']}/{score_month}.json"
        record = {
            'child_id': h['child_id'],
            'parish': h['parish'],
            'score_month': score_month,
            'total_score': h['total_score'],
            'age_bracket': h.get('age_bracket', ''),
            'approved_by': approved_by,
            'approved_at': datetime.now(timezone.utc).isoformat()
        }
        s3_client.put_object(
            Bucket=BRONZE_BUCKET,
            Key=s3_key,
            Body=json.dumps(record),
            ContentType='application/json'
        )
        s3_written += 1

    conn.commit()
    conn.close()

    print(f"Inserted {inserted} honorees into PostgreSQL for {score_month}")
    print(f"Wrote {s3_written} honoree records to S3")

    return {
        'status': 'completed',
        'score_month': score_month,
        'inserted': inserted,
        's3_written': s3_written,
        'approved_by': approved_by
    }