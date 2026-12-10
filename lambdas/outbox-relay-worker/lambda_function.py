import json
import os
import psycopg2
import boto3
from datetime import datetime, timezone

# SQS client
sqs_client = boto3.client('sqs')

# Environment variables
DB_HOST = os.environ['DB_HOST']
DB_NAME = os.environ['DB_NAME']
DB_USER = os.environ['DB_USER']
DB_PASSWORD = os.environ['DB_PASSWORD']
RETRY_QUEUE_URL = os.environ['RETRY_QUEUE_URL']
BATCH_SIZE = int(os.environ.get('BATCH_SIZE', '100'))

def lambda_handler(event, context):
    """
    Relay worker: Drains outbox table → publishes to SQS
    
    Triggered by: EventBridge (every 1 minute)
    
    Process:
    1. SELECT pending events (LIMIT batch_size)
    2. For each event:
       a. Send to SQS
       b. Mark as 'published' in outbox
    3. Log metrics
    """
    
    conn = None
    published_count = 0
    failed_count = 0
    
    try:
        # Connect to database
        conn = psycopg2.connect(
            host=DB_HOST,
            database=DB_NAME,
            user=DB_USER,
            password=DB_PASSWORD
        )
        
        cursor = conn.cursor()
        
        # Fetch pending events (oldest first)
        cursor.execute("""
            SELECT 
                id,
                event_id,
                event_type,
                aggregate_type,
                aggregate_id,
                payload,
                retry_count,
                max_retries
            FROM outbox
            WHERE status = 'pending'
            ORDER BY created_at ASC
            LIMIT %s
        """, (BATCH_SIZE,))
        
        pending_events = cursor.fetchall()
        
        print(f" Found {len(pending_events)} pending events")
        
        # Process each event
        for row in pending_events:
            (
                outbox_id,
                event_id,
                event_type,
                aggregate_type,
                aggregate_id,
                payload,
                retry_count,
                max_retries
            ) = row
            
            try:
                # Send to SQS
                response = sqs_client.send_message(
                    QueueUrl=RETRY_QUEUE_URL,
                    MessageBody=json.dumps({
                        'outbox_id': outbox_id,
                        'event_id': event_id,
                        'event_type': event_type,
                        'aggregate_type': aggregate_type,
                        'aggregate_id': aggregate_id,
                        'payload': payload  # Already a dict (JSONB → Python)
                    }),
                    MessageAttributes={
                        'event_type': {
                            'StringValue': event_type,
                            'DataType': 'String'
                        },
                        'event_id': {
                            'StringValue': event_id,
                            'DataType': 'String'
                        }
                    }
                )
                
                # Mark as published in outbox
                cursor.execute("""
                    UPDATE outbox
                    SET 
                        status = 'published',
                        published_at = %s
                    WHERE id = %s
                """, (datetime.now(timezone.utc), outbox_id))
                
                conn.commit()
                
                published_count += 1
                print(f" Published event {event_id} (outbox_id={outbox_id}, SQS MessageId={response['MessageId']})")
                
            except Exception as e:
                # SQS send failed - increment retry count
                print(f" Failed to publish event {event_id}: {e}")
                
                cursor.execute("""
                    UPDATE outbox
                    SET 
                        retry_count = retry_count + 1,
                        last_error = %s
                    WHERE id = %s
                """, (str(e), outbox_id))
                
                # If max retries exceeded, mark as dead
                if retry_count + 1 >= max_retries:
                    cursor.execute("""
                        UPDATE outbox
                        SET status = 'dead'
                        WHERE id = %s
                    """, (outbox_id,))
                    
                    print(f"💀 Event {event_id} marked as DEAD after {retry_count + 1} retries")
                
                conn.commit()
                failed_count += 1
        
        # Log summary
        print(f"""
        Relay worker summary:
        - Pending events found: {len(pending_events)}
        - Successfully published: {published_count}
        - Failed: {failed_count}
        """)
        
        return {
            'statusCode': 200,
            'body': json.dumps({
                'pending_found': len(pending_events),
                'published': published_count,
                'failed': failed_count
            })
        }
        
    except Exception as e:
        print(f" Relay worker error: {e}")
        return {
            'statusCode': 500,
            'body': json.dumps({'error': str(e)})
        }
    
    finally:
        if conn:
            conn.close()
