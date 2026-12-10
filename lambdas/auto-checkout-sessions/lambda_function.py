import json
import os
import uuid
import psycopg2
from datetime import datetime, timezone


def lambda_handler(event, context):
    """
    jlf-auto-checkout-sessions-dev

    Purpose:
      - Find reading_sessions checked in today that are still open (checked_out_at IS NULL)
      - Auto-close them at 6:00pm (same day as checked_in_at)
      - Write a CANONICAL outbox event (envelope + payload) for Bronze

    Notes:
      - reading_sessions has NO minutes_read column (we only compute minutes_read for the outbox payload)
      - reading_sessions timestamps are "timestamp without time zone" (we write naive for DB, isoformat for payload)
    """

    # --- REQUIRED ENV VARS ---
    # Set these in Lambda > Configuration > Environment variables
    DB_HOST = os.environ["DB_HOST"]
    DB_NAME = os.environ["DB_NAME"]
    DB_USER = os.environ["DB_USER"]
    DB_PASSWORD = os.environ["DB_PASSWORD"]

    # Optional: default librarian id (you said you want a default clause)
    DEFAULT_LIBRARIAN_ID = os.environ.get("DEFAULT_LIBRARIAN_ID")  # e.g. "bbbbbbbb-1111-1111-1111-111111111111"

    conn = None
    cursor = None

    try:
        # Connect to PostgreSQL
        conn = psycopg2.connect(
            host=DB_HOST,
            database=DB_NAME,
            user=DB_USER,
            password=DB_PASSWORD,
            port=5432,
        )
        cursor = conn.cursor()

        # Find all open sessions; we'll auto-close only those already past their
        # computed same-day 6:00pm checkout_time.
        cursor.execute(
            """
            SELECT id, child_id, branch_id, librarian_id, checked_in_at
            FROM reading_sessions
            WHERE checked_out_at IS NULL
            ORDER BY checked_in_at ASC
            """
        )

        stale_sessions = cursor.fetchall()

        if not stale_sessions:
            print("No stale sessions found")
            return {"statusCode": 200, "sessions_closed": 0}

        print(f"Found {len(stale_sessions)} open sessions to evaluate for auto-checkout")

        sessions_closed = 0
        now_naive_utc = datetime.utcnow()

        for (session_id, child_id, branch_id, librarian_id, checked_in_at) in stale_sessions:
            # 1) Compute the checkout_time = 6:00pm same calendar day as checked_in_at
            # checked_in_at is timestamp without timezone (naive datetime)
            checkout_time = checked_in_at.replace(hour=18, minute=0, second=0, microsecond=0)

            # Only close sessions whose target checkout_time has actually passed.
            if checkout_time > now_naive_utc:
                continue

            # Guard: if someone checked in after 6pm (weird but possible), don't go negative
            minutes_read = int(max(0, (checkout_time - checked_in_at).total_seconds() // 60))

            # 2) Update ONLY checked_out_at in reading_sessions
            cursor.execute(
                """
                UPDATE reading_sessions
                SET checked_out_at = %s
                WHERE id = %s
                """,
                (checkout_time, session_id),
            )

            # 3) Insert CANONICAL outbox event (envelope + payload)
            event_id = str(uuid.uuid4())
            event_ts = datetime.now(timezone.utc)

            effective_librarian_id = str(librarian_id) if librarian_id else DEFAULT_LIBRARIAN_ID

            outbox_payload = {
                "envelope": {
                    "event_id": event_id,
                    "event_type": "checkout",
                    "event_timestamp": event_ts.isoformat(),
                    "source_system": "jlf-auto-checkout-lambda",
                    "schema_version": "1.0",
                    "partition_date": event_ts.strftime("%Y-%m-%d"),
                },
                "payload": {
                    "session_id": str(session_id),
                    "child_id": str(child_id),
                    "branch_id": str(branch_id),
                    "librarian_id": effective_librarian_id,  # can be None if you didn't set DEFAULT_LIBRARIAN_ID
                    "checked_in_at": checked_in_at.isoformat(),
                    # payload timestamp should be explicit; attach UTC for clarity
                    "checked_out_at": checkout_time.replace(tzinfo=timezone.utc).isoformat(),
                    "minutes_read": minutes_read,
                    "books": [],
                    "client_id": "auto-checkout-lambda",
                    "auto_checkout": True,
                },
            }

            cursor.execute(
                """
                INSERT INTO outbox (
                    event_id,
                    event_type,
                    aggregate_type,
                    aggregate_id,
                    payload,
                    status
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    event_id,
                    "checkout",
                    "reading_session",
                    session_id,
                    json.dumps(outbox_payload),
                    "pending",
                ),
            )

            sessions_closed += 1
            print(f"Auto-checked out session {session_id} at 6pm; outbox_event={event_id}")

        # Commit once at end (batch-style)
        conn.commit()

        return {"statusCode": 200, "sessions_closed": sessions_closed}

    except Exception as e:
        if conn:
            conn.rollback()
        print(f"Auto-checkout failed: {e}")
        return {"statusCode": 500, "error": str(e)}

    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
