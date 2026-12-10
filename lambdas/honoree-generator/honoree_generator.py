import json
import os
import boto3
import time
import urllib.parse
from datetime import datetime, timezone

sns_client = boto3.client('sns')
athena_client = boto3.client('athena', region_name='us-east-1')

SNS_TOPIC_ARN = os.environ['SNS_TOPIC_ARN']
ATHENA_RESULTS_BUCKET = os.environ['ATHENA_RESULTS_BUCKET']

def run_athena_query(sql, results_bucket):
    response = athena_client.start_query_execution(
        QueryString=sql,
        ResultConfiguration={
            'OutputLocation': f's3://{results_bucket}/athena-results/step-functions/'
        },
        QueryExecutionContext={'Database': 'jlf_gold'}
    )
    query_id = response['QueryExecutionId']
    
    for _ in range(60):
        status = athena_client.get_query_execution(
            QueryExecutionId=query_id
        )['QueryExecution']['Status']['State']
        if status == 'SUCCEEDED':
            break
        if status in ('FAILED', 'CANCELLED'):
            raise Exception(f"Athena query {status}: {query_id}")
        time.sleep(2)
    
    results = athena_client.get_query_results(QueryExecutionId=query_id)
    rows = results['ResultSet']['Rows']
    if len(rows) <= 1:
        return []
    
    headers = [col['VarCharValue'] for col in rows[0]['Data']]
    return [
        dict(zip(headers, [col.get('VarCharValue', '') for col in row['Data']]))
        for row in rows[1:]
    ]

def lambda_handler(event, context):
    now = datetime.now(timezone.utc)
    
    # Use override_month if provided (for testing), otherwise use current month
    score_month = event.get('score_month', f"{now.year}-{now.month:02d}-01")
    task_token = event.get('task_token')
    
    print(f"Running honoree generator for score_month={score_month}")
    
    honorees = run_athena_query(f"""
        SELECT 
            child_id,
            parish,
            age_bracket,
            total_score,
            visit_days,
            total_books,
            genre_count
        FROM fct_monthly_rankings
        WHERE parish_rank = 1
          AND repeat_eligible = true
          AND cast(score_month as date) = date '{score_month}'
        ORDER BY parish, age_bracket
    """, ATHENA_RESULTS_BUCKET)
    
    print(f"Found {len(honorees)} honorees")
    
    if not honorees:
        print(f"No honorees found for {score_month} - ending workflow")
        return {
            'status': 'no_honorees',
            'score_month': score_month,
            'honorees': []
        }
    
    lines = [
        f"JLF Monthly Honoree Review — {score_month}",
        "=" * 50,
        "",
        f"{len(honorees)} honoree(s) selected for approval:",
        ""
    ]
    
    for h in honorees:
        lines.append(f"Parish: {h['parish']} | Bracket: {h['age_bracket']}")
        lines.append(f"Child ID: {h['child_id']}")
        lines.append(f"Score: {h['total_score']} | Days: {h['visit_days']} | Books: {h['total_books']} | Genres: {h['genre_count']}")
        lines.append("")
    
    approval_url = (
        "https://wszkv1szd4.execute-api.us-east-1.amazonaws.com/admin/approve-honorees"
        f"?token={urllib.parse.quote(str(task_token), safe='')}"
        f"&month={score_month}"
    )
    lines.append("To approve these honorees, click the link below:")
    lines.append("")
    lines.append(approval_url)
    lines.append("")
    lines.append("This link is single-use and will expire if the workflow times out.")
    
    print(f"Publishing to SNS topic {SNS_TOPIC_ARN}")
    
    sns_client.publish(
        TopicArn=SNS_TOPIC_ARN,
        Subject=f"JLF Honoree Approval Required — {score_month}",
        Message="\n".join(lines)
    )
    
    print("SNS published successfully")
    
    return {
        'status': 'pending_approval',
        'score_month': score_month,
        'honoree_count': len(honorees),
        'honorees': honorees,
        'task_token': task_token
    }
