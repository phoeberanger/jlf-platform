import json
import os
import boto3
import psycopg2
from datetime import datetime, timezone

# AWS clients
s3_client = boto3.client('s3')

# Environment variables
DB_HOST = os.environ['DB_HOST']
DB_NAME = os.environ['DB_NAME']
DB_USER = os.environ['DB_USER']
DB_PASSWORD = os.environ['DB_PASSWORD']
BRONZE_BUCKET = os.environ['BRONZE_BUCKET']

def lambda_handler(event, context):
    """
    Bronze writer: Consumes SQS messages → writes to S3 Bronze
    
    Triggered by: SQS (automatic when messages arrive)
    
    Process:
    1. Parse SQS message
    2. Extract event data
    3. Write to S3 Bronze (partitioned by event_type and date)
    4. Update outbox status to 'completed'
    5. Return success (SQS auto-deletes message)
    
    On failure:
    - Exception thrown → SQS retries (visibility timeout)
    - After 3 failures → message goes to DLQ
    """
    
    conn = None
    success_count = 0
    failed_count = 0
    
    try:
        # Connect to database (for updating outbox)
        conn = psycopg2.connect(
            host=DB_HOST,
            database=DB_NAME,
            user=DB_USER,
            password=DB_PASSWORD
        )
        cursor = conn.cursor()
        
        # Process each SQS record (batch processing)
        for record in event['Records']:
            try:
                # Parse SQS message body
                message_body = json.loads(record['body'])
                
                outbox_id = message_body['outbox_id']
                event_id = message_body['event_id']
                event_type = message_body['event_type']
                payload = message_body['payload']
                
                # Extract partition date from envelope
                envelope = payload.get('envelope', {})
                partition_date = envelope.get('partition_date')
                
                if not partition_date:
                    # Fallback: extract from event_timestamp
                    event_timestamp = envelope.get('event_timestamp', datetime.now(timezone.utc).isoformat())
                    partition_date = event_timestamp[:10]  # YYYY-MM-DD
                
                # Build S3 key (partitioned path)
                s3_key = f"event_type={event_type}/dt={partition_date}/{event_id}.json"
                
                # Write to S3 Bronze
                s3_client.put_object(
                    Bucket=BRONZE_BUCKET,
                    Key=s3_key,
                    Body=(json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n"),
                    ContentType='application/json',
                    Metadata={
                        'event_id': event_id,
                        'event_type': event_type,
                        'outbox_id': str(outbox_id)
                    }
                )
                
                print(f"✅ S3 write successful: s3://{BRONZE_BUCKET}/{s3_key}")
                
                # Update outbox status to 'completed'
                cursor.execute("""
                    UPDATE outbox
                    SET 
                        status = 'completed',
                        completed_at = %s
                    WHERE id = %s
                """, (datetime.now(timezone.utc), outbox_id))
                
                conn.commit()
                
                print(f"✅ Outbox marked completed: outbox_id={outbox_id}")
                
                success_count += 1
                
            except Exception as e:
                # This specific message failed
                print(f"❌ Failed to process message: {e}")
                print(f"   Message body: {record['body']}")
                
                # Rollback this message's DB update
                conn.rollback()
                
                failed_count += 1
                
                # Re-raise to trigger SQS retry
                raise
        
        # Log summary
        print(f"""
        📊 Bronze writer summary:
        - Messages processed: {len(event['Records'])}
        - Successfully written: {success_count}
        - Failed: {failed_count}
        """)
        
        return {
            'statusCode': 200,
            'body': json.dumps({
                'processed': len(event['Records']),
                'success': success_count,
                'failed': failed_count
            })
        }
        
    except Exception as e:
        print(f" Bronze writer error: {e}")
        
        # Return error to trigger SQS retry
        raise
    
    finally:
        if conn:
            conn.close()
