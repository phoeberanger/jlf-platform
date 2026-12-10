import json
import os
import boto3
import time

sfn_client = boto3.client('stepfunctions')
athena_client = boto3.client('athena', region_name='us-east-1')

ATHENA_RESULTS_BUCKET = os.environ['ATHENA_RESULTS_BUCKET']


def run_athena_query(sql):
    """
    Execute a SQL query against jlf_gold in Athena and return rows as list of dicts.
    Polls until complete or raises on failure.
    """
    response = athena_client.start_query_execution(
        QueryString=sql,
        ResultConfiguration={
            'OutputLocation': f's3://{ATHENA_RESULTS_BUCKET}/athena-results/approval/'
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


def html_response(status_code, title, body_html):
    """
    Return a Lambda Function URL response with HTML content.
    JLS leadership sees this page after clicking the approval link.
    """
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title} — Jamaica Literacy Foundation</title>
    <style>
        body {{ font-family: Georgia, serif; max-width: 600px; margin: 60px auto; padding: 0 24px; color: #1a1a1a; }}
        h1 {{ color: #1a5c2a; font-size: 1.5rem; }}
        .card {{ background: #f7f7f7; border-left: 4px solid #1a5c2a; padding: 16px 20px; margin: 24px 0; border-radius: 4px; }}
        .honoree {{ margin-bottom: 12px; padding-bottom: 12px; border-bottom: 1px solid #ddd; }}
        .honoree:last-child {{ border-bottom: none; margin-bottom: 0; }}
        .label {{ font-size: 0.8rem; color: #666; text-transform: uppercase; letter-spacing: 0.05em; }}
        .error {{ border-left-color: #c0392b; }}
    </style>
</head>
<body>
    <h1>Jamaica Literacy Foundation</h1>
    {body_html}
</body>
</html>"""
    return {
        'statusCode': status_code,
        'headers': {'Content-Type': 'text/html'},
        'body': html
    }


def lambda_handler(event, context):
    """
    Approval endpoint for the JLF monthly honoree selection workflow.

    Accepts GET requests from Lambda Function URL.
    Query parameters:
        token  — Step Functions task token (from approval email link)
        month  — score_month in YYYY-MM-DD format (e.g. 2026-03-01)

    Flow:
        1. Validate token and month are present
        2. Query fct_monthly_rankings in Gold for approved honorees
        3. Call StepFunctions.SendTaskSuccess with token + honoree payload
        4. Return HTML confirmation page to JLS reviewer

    Security:
        The task token is long, random, and single-use. Step Functions
        rejects any token that has already been used or has expired.
        No additional auth is required for this internal approval flow.
    """

    # Lambda Function URL passes query params here
    params = event.get('queryStringParameters') or {}
    task_token = params.get('token')
    score_month = params.get('month')

    # Validate required parameters
    if not task_token or not score_month:
        return html_response(400, 'Missing Parameters', """
            <div class="card error">
                <p><strong>Invalid approval link.</strong></p>
                <p>This link is missing required parameters. Please use the link from your approval email.</p>
            </div>
        """)

    # Re-query Gold for the honorees for this month
    # Gold is the source of truth — no need to pass honoree data through the URL
    try:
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
        """)
    except Exception as e:
        print(f"Athena query failed: {e}")
        return html_response(500, 'Query Failed', f"""
            <div class="card error">
                <p><strong>Could not retrieve honoree data.</strong></p>
                <p>Error: {str(e)}</p>
                <p>Please contact the platform administrator.</p>
            </div>
        """)

    if not honorees:
        return html_response(404, 'No Honorees Found', f"""
            <div class="card error">
                <p><strong>No honorees found for {score_month}.</strong></p>
                <p>The rankings may not have been generated yet, or no eligible children were found.</p>
            </div>
        """)

    # Send task success to Step Functions — this resumes the workflow
    # The honorees payload becomes the event that the approver Lambda receives
    try:
        sfn_client.send_task_success(
            taskToken=task_token,
            output=json.dumps({
                'approved': True,
                'score_month': score_month,
                'approved_by': 'jls_leadership',
                'honorees': honorees
            })
        )
    except sfn_client.exceptions.TaskTimedOut:
        return html_response(410, 'Link Expired', """
            <div class="card error">
                <p><strong>This approval link has expired.</strong></p>
                <p>The workflow timed out. Please contact the platform administrator to re-run the selection.</p>
            </div>
        """)
    except sfn_client.exceptions.InvalidToken:
        return html_response(400, 'Invalid Token', """
            <div class="card error">
                <p><strong>This approval link is invalid or has already been used.</strong></p>
                <p>Each link can only be used once.</p>
            </div>
        """)
    except Exception as e:
        print(f"SendTaskSuccess failed: {e}")
        return html_response(500, 'Approval Failed', f"""
            <div class="card error">
                <p><strong>Approval could not be completed.</strong></p>
                <p>Error: {str(e)}</p>
                <p>Please contact the platform administrator.</p>
            </div>
        """)

    # Build confirmation page showing who was approved
    honoree_cards = ""
    for h in honorees:
        honoree_cards += f"""
        <div class="honoree">
            <div class="label">Parish</div>
            <strong>{h['parish']} — {h['age_bracket']}</strong><br>
            <div class="label" style="margin-top:8px">Score</div>
            {h['total_score']} pts &nbsp;·&nbsp; {h['visit_days']} days &nbsp;·&nbsp; {h['total_books']} books &nbsp;·&nbsp; {h['genre_count']} genres
        </div>"""

    return html_response(200, 'Honorees Approved', f"""
        <h2>✓ Honorees Approved</h2>
        <p>The following {len(honorees)} honoree(s) for <strong>{score_month}</strong> have been approved.
        Guardian notifications will be sent shortly.</p>
        <div class="card">
            {honoree_cards}
        </div>
        <p style="color:#666; font-size:0.9rem">This approval has been recorded. This link cannot be used again.</p>
    """)
