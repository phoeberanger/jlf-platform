import boto3
import json
import os
import psycopg2
import re  # Added for regex path matching on consent routes e.g. /children/{id}/consent
from datetime import datetime, timezone
import uuid
import base64

def get_connection():
    return psycopg2.connect(
        host=os.environ['DB_HOST'],
        database=os.environ['DB_NAME'],
        user=os.environ['DB_USER'],
        password=os.environ['DB_PASSWORD']
    )

# AWS clients (kept here even if this lambda doesn't write directly to S3/SQS —
# the outbox publisher lambda handles S3 writes, but these may be needed for future handlers)
s3_client = boto3.client('s3')
sqs_client = boto3.client('sqs')

BRONZE_BUCKET = os.environ.get('BRONZE_BUCKET', 'jlf-data-bronze-dev')
RETRY_QUEUE_URL = os.environ.get('RETRY_QUEUE_URL', '')

VALID_GENRES = ['Fiction', 'Non-Fiction', 'Fantasy', 'Science', 'Biography', 'History', 'Poetry', 'Mystery']

# Policy version string — update this whenever JLF publishes a new safeguarding policy.
# Changing this forces every librarian to re-acknowledge before they can use the system.
# Format: YYYY-MM-vN (e.g. 2026-02-v1)
CURRENT_POLICY_VERSION = "2026-02-v1"


def get_header(event, name):
    headers = event.get('headers') or {}
    for k, v in headers.items():
        if k.lower() == name.lower():
            return v
    return ''


def get_librarian_from_token(event):
    """
    Extract librarian identity from Cognito JWT token payload.
    NOTE: This decodes the payload but does NOT verify the JWT signature.
    Signature verification is handled upstream by the API Gateway JWT Authorizer
    (jlf-cognito-authorizer), which checks against the Cognito JWKS endpoint before
    this Lambda ever runs. So by the time we're here, the token is already trusted.
    We just decode it to read the claims (sub, email, name).
    """
    try:
        auth_header = get_header(event, 'Authorization')
        if not auth_header or not auth_header.startswith('Bearer '):
            return None

        token = auth_header[7:]
        parts = token.split('.')
        if len(parts) < 2:
            return None

        # JWT is three base64url segments: header.payload.signature
        # We only need the payload (index 1)
        payload_b64 = parts[1]
        padding = '=' * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + padding).decode('utf-8'))

        cognito_sub = payload.get('sub')
        if not cognito_sub:
            return None

        return {
            'cognito_sub': cognito_sub,
            'email': payload.get('email'),
            'name': payload.get('name', payload.get('email'))
        }
    except Exception:
        return None


def normalize_books(books):
    """
    Canonicalize book fields for Bronze/Athena stability.
    Always emit:
      - book_title
      - book_genre
      - notes
    Accept:
      - notes (preferred)
      - librarian_notes (legacy) -> mapped to notes
    This ensures the Bronze S3 schema stays consistent even if old PWA versions
    send librarian_notes instead of notes.
    """
    normalized = []
    for b in (books or []):
        normalized.append({
            "book_title": b.get("book_title"),
            "book_genre": b.get("book_genre"),
            "notes": b.get("notes") if b.get("notes") is not None else b.get("librarian_notes")
        })
    return normalized


def resolve_librarian_id(cursor, cognito_sub):
    """
    Resolve internal librarians.id (UUID) using the Cognito subject (sub) claim.
    This is the bridge between the Cognito identity world and our PostgreSQL world.
    Every librarian must have their cognito_sub populated in the librarians table
    for this to work. If the mapping doesn't exist, the handler returns 403 —
    this prevents authenticated-but-unmapped Cognito users from doing anything.
    """
    if not cognito_sub:
        return None

    cursor.execute("""
        SELECT id
        FROM librarians
        WHERE cognito_sub = %s
        LIMIT 1
    """, (cognito_sub,))
    row = cursor.fetchone()
    return row[0] if row else None


# ============================================================
# CONSENT & SAFEGUARDING HELPERS
# Added 2026-02-21 as part of the consent module.
# These are used by the consent handlers below.
# ============================================================

def get_current_consent(cursor, child_id):
    """
    Returns the most recent consent record for a child, or None if none exists.
    consent_records is append-only — we never update rows, only insert new ones.
    So 'current' consent = the row with the latest created_at for this child_id.
    """
    cursor.execute("""
        SELECT program_participation, jls_conversation,
               public_recognition, photo_video,
               paper_form_signed_date, created_at
        FROM consent_records
        WHERE child_id = %s
        ORDER BY created_at DESC
        LIMIT 1
    """, (child_id,))
    row = cursor.fetchone()
    if not row:
        return None
    return {
        "program_participation": row[0],
        "jls_conversation":      row[1],
        "public_recognition":    row[2],
        "photo_video":           row[3],
        "paper_form_signed_date": str(row[4]),
        "recorded_at":           row[5].isoformat()
    }


def check_policy_acknowledged(cursor, librarian_id):
    """
    Returns True if the librarian has acknowledged the current safeguarding policy version.
    Used at login to gate access — if False, the PWA redirects to the policy screen.
    Each time CURRENT_POLICY_VERSION changes, all librarians must re-acknowledge.
    """
    cursor.execute("""
        SELECT 1 FROM policy_acknowledgments
        WHERE librarian_id = %s AND policy_version = %s
        LIMIT 1
    """, (librarian_id, CURRENT_POLICY_VERSION))
    return cursor.fetchone() is not None


# ============================================================
# MAIN ROUTER
# ============================================================

def lambda_handler(event, context):
    method = event.get('httpMethod') or event.get('requestContext', {}).get('http', {}).get('method')
    path = event.get('path') or event.get('requestContext', {}).get('http', {}).get('path')

    # CORS preflight — browsers send OPTIONS before any cross-origin request.
    # We return 204 immediately without auth checks.
    if method == 'OPTIONS':
        return {
            'statusCode': 204,
            'headers': {
                'Access-Control-Allow-Origin': '*',
                'Access-Control-Allow-Methods': 'GET,POST,OPTIONS',
                'Access-Control-Allow-Headers': 'content-type,authorization',
            },
            'body': ''
        }

    # All non-OPTIONS requests require a valid Cognito JWT.
    # get_librarian_from_token decodes the bearer token from the Authorization header.
    librarian = get_librarian_from_token(event)
    if not librarian:
        return response(401, {'error': 'Unauthorized'})

    conn = get_connection()
    try:
        # --- Existing routes ---

        if method == 'GET' and path == '/children':
            return handle_get_children(event, conn)

        elif method == 'POST' and path == '/sessions/checkin':
            return handle_checkin(event, conn, librarian)

        elif method == 'POST' and path == '/sessions/checkout':
            return handle_checkout(event, conn, librarian)

        elif method == 'GET' and path == '/sessions/active':
            return handle_get_active_sessions(event, conn)

        # --- Consent & safeguarding routes (added 2026-02-21) ---
        # These use regex matching because the path contains a variable child UUID
        # e.g. /children/abc-123/consent

        elif method == 'POST' and path == '/children/register':
            cursor = conn.cursor()
            result = handle_register_child(event, cursor, librarian, conn)
            cursor.close()
            return result

        elif method == 'GET' and re.match(r'^/children/[^/]+/consent$', path):
            cursor = conn.cursor()
            result = handle_get_consent(event, cursor, librarian, conn)
            cursor.close()
            return result

        elif method == 'POST' and re.match(r'^/children/[^/]+/consent$', path):
            cursor = conn.cursor()
            result = handle_update_consent(event, cursor, librarian, conn)
            cursor.close()
            return result

        elif method == 'POST' and re.match(r'^/children/[^/]+/anonymise$', path):
            cursor = conn.cursor()
            result = handle_anonymise_child(event, cursor, librarian, conn)
            cursor.close()
            return result

        elif method == 'POST' and path == '/librarians/policy-ack':
            cursor = conn.cursor()
            result = handle_policy_ack(event, cursor, librarian, conn)
            cursor.close()
            return result

        elif method == 'GET' and path == '/librarians/me':
            cursor = conn.cursor()
            result = handle_get_me(event, cursor, librarian, conn)
            cursor.close()
            return result

        elif method == 'GET' and path == '/librarians/me/policy-ack':
            cursor = conn.cursor()
            result = handle_get_policy_ack(event, cursor, librarian, conn)
            cursor.close()
            return result

        else:
            return {
                'statusCode': 404,
                'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
                'body': json.dumps({'error': f'Not found: {method} {path}'})
            }
    finally:
        conn.close()


# ============================================================
# EXISTING HANDLERS
# ============================================================

def handle_get_active_sessions(event, conn):
    """GET /sessions/active - Returns sessions where checked_out_at IS NULL"""
    cursor = conn.cursor()
    try:
        cursor.execute("""
            SELECT 
                rs.id,
                rs.child_id,
                c.first_name,
                c.last_name,
                rs.checked_in_at,
                rs.branch_id
            FROM reading_sessions rs
            JOIN children c ON rs.child_id = c.id
            WHERE rs.checked_out_at IS NULL
            ORDER BY rs.checked_in_at DESC
        """)

        sessions = []
        for row in cursor.fetchall():
            sessions.append({
                'session_id': str(row[0]),
                'child_id': str(row[1]),
                'child_name': f"{row[2]} {row[3]}",
                'checked_in_at': row[4].isoformat(),
                'branch_id': str(row[5])
            })

        return response(200, {'active_sessions': sessions})

    except Exception as e:
        return response(500, {'error': str(e)})
    finally:
        cursor.close()


def handle_checkin(event, conn, librarian):
    """
    POST /sessions/checkin
    - Inserts reading_sessions row
    - Inserts outbox row (canonical envelope + payload)

    Past issues:
    - Timestamp parsing: DB column is timestamp WITHOUT time zone, so we store naive UTC
      (ts.replace(tzinfo=None)). Storing tz-aware timestamps caused type mismatch errors.
    - Duplicate check-ins: Added FOR UPDATE lock + 409 response to prevent the same child
      being checked in twice if two requests arrive simultaneously (race condition fix).
    - Auth: librarian_id is resolved from cognito_sub, not passed from the client.
      This prevents a malicious client from spoofing a different librarian's identity.
    """
    cursor = conn.cursor()
    try:
        body = json.loads(event.get('body', '{}'))

        child_id = body.get('child_id')
        branch_id = body.get('branch_id')
        client_id = body.get('client_id')

        # Resolve internal librarian id from mapped Cognito subject.
        # Returns None if no librarians row has this cognito_sub — results in 403 below.
        librarian_id = resolve_librarian_id(cursor, librarian.get('cognito_sub'))

        if not all([child_id, branch_id, client_id, librarian_id]):
            return response(403, {
                'error': 'No librarian mapping found for authenticated Cognito user'
            })

        # Consent gate — block check-in if child has no program_participation consent.
        # This is the safeguarding enforcement point. No session can be created
        # for a child whose guardian has not consented to program participation.
        cursor.execute("""
            SELECT program_participation
            FROM consent_records
            WHERE child_id = %s
            ORDER BY created_at DESC
            LIMIT 1
        """, (child_id,))
        consent_row = cursor.fetchone()
        if not consent_row or not consent_row[0]:
            return response(403, {
                'error': 'Cannot check in: no program participation consent on record for this child.'
            })

        # Enforce one active session per child.
        # FOR UPDATE reduces race risk when concurrent check-ins arrive for the same child.
        # If a session already exists with no checked_out_at, return 409 Conflict.
        cursor.execute("""
            SELECT id, checked_in_at
            FROM reading_sessions
            WHERE child_id = %s
              AND checked_out_at IS NULL
            ORDER BY checked_in_at DESC
            LIMIT 1
            FOR UPDATE
        """, (child_id,))
        existing_active = cursor.fetchone()

        if existing_active:
            return response(409, {
                'error': 'Child already has an active session',
                'session_id': str(existing_active[0]),
                'checked_in_at': existing_active[1].isoformat()
            })

        event_id = str(uuid.uuid4())
        ts = datetime.now(timezone.utc)

        # Insert session (DB column is timestamp without time zone -> store naive UTC)
        cursor.execute("""
            INSERT INTO reading_sessions (child_id, branch_id, librarian_id, checked_in_at, client_id)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id
        """, (child_id, branch_id, librarian_id, ts.replace(tzinfo=None), client_id))

        session_id = cursor.fetchone()[0]

        # Build the outbox payload — canonical envelope wraps the business payload.
        # The outbox publisher lambda reads this and writes to S3 Bronze.
        outbox_payload = {
            "envelope": {
                "event_id": event_id,
                "event_type": "checkin",
                "event_timestamp": ts.isoformat(),
                "source_system": "jlf-pwa-lambda",
                "schema_version": "1.0",
                "partition_date": ts.strftime("%Y-%m-%d")
            },
            "payload": {
                "session_id": str(session_id),
                "child_id": str(child_id),
                "branch_id": str(branch_id),
                "librarian_id": str(librarian_id),
                "checked_in_at": ts.isoformat(),
                "checked_out_at": None,
                "minutes_read": None,
                "books": [],
                "client_id": str(client_id)
            }
        }

        cursor.execute("""
            INSERT INTO outbox (
                event_id,
                event_type,
                aggregate_type,
                aggregate_id,
                payload,
                status
            ) VALUES (%s, %s, %s, %s, %s, %s)
        """, (
            event_id,
            "checkin",
            "reading_session",
            session_id,
            json.dumps(outbox_payload),
            "pending"
        ))

        conn.commit()

        return response(201, {
            'message': 'Check-in successful',
            'session_id': str(session_id),
            'event_id': event_id
        })

    except Exception as e:
        conn.rollback()
        return response(500, {'error': str(e)})
    finally:
        cursor.close()


def handle_get_children(event, conn):
    """GET /children - Returns all active children for the roster"""
    cursor = conn.cursor()
    try:
        cursor.execute("""
            SELECT id, first_name, last_name, parish 
            FROM children 
            WHERE is_active = TRUE
        """)

        rows = cursor.fetchall()
        children = [
            {
                'id': str(row[0]),
                'first_name': row[1],
                'last_name': row[2],
                'parish': row[3]
            }
            for row in rows
        ]

        return response(200, {'children': children})

    except Exception as e:
        return response(500, {'error': str(e)})
    finally:
        cursor.close()


def handle_checkout(event, conn, librarian):
    """
    POST /sessions/checkout

    Request body:
    {
        "session_id": "uuid",
        "client_id": "uuid",
        "books": [
            {"book_title": "...", "book_genre": "...", "notes": "..."}   // or legacy librarian_notes
        ]
    }

    Past issues:
    - books = [] must be defined before the try block to avoid "unbound local" errors
      in the except/finally blocks if the exception happens before books is assigned.
    - Book dedup: ON CONFLICT (session_id, book_title, client_id) DO NOTHING prevents
      duplicate reading_log rows if the PWA retries an offline-queued checkout.
    - minutes_read is computed in SQL using EXTRACT(EPOCH...) to avoid Python timezone math.
    - normalize_books() maps legacy librarian_notes -> notes for Bronze schema stability.
    """
    cursor = conn.cursor()
    books = []  # ensure always defined before try block (prevents "unbound local" issues)
    try:
        body = json.loads(event.get('body', '{}'))

        session_id = body.get('session_id')
        # Resolve internal librarian id from mapped Cognito subject.
        librarian_id = resolve_librarian_id(cursor, librarian.get('cognito_sub'))
        client_id = body.get('client_id')
        books = normalize_books(body.get('books', []))

        # Validation
        if not all([session_id, librarian_id, client_id]):
            return response(403, {
                'error': 'No librarian mapping found for authenticated Cognito user'
            })

        if not books:
            return response(400, {'error': 'At least one book is required'})

        for i, book in enumerate(books):
            if not book.get('book_title'):
                return response(400, {'error': f'Book {i+1} missing book_title'})
            if not book.get('book_genre'):
                return response(400, {'error': f'Book {i+1} missing book_genre'})
            if book.get('book_genre') not in VALID_GENRES:
                return response(400, {'error': f'Book {i+1} invalid genre. Valid: {VALID_GENRES}'})

        # Event metadata
        event_id = str(uuid.uuid4())
        event_timestamp = datetime.now(timezone.utc)

        # Verify session exists and hasn't already been checked out
        cursor.execute("""
            SELECT id, child_id, branch_id, checked_in_at, checked_out_at
            FROM reading_sessions
            WHERE id = %s
        """, (session_id,))
        session = cursor.fetchone()

        if not session:
            return response(404, {'error': 'Session not found'})

        if session[4] is not None:
            return response(400, {'error': 'Session already checked out'})

        child_id = session[1]
        branch_id = session[2]

        # Update reading_sessions (DB column is timestamp without time zone -> store naive UTC)
        # minutes_read computed in SQL to avoid Python-side timezone arithmetic issues
        cursor.execute("""
            UPDATE reading_sessions
            SET checked_out_at = %s
            WHERE id = %s
            RETURNING
                id,
                child_id,
                branch_id,
                checked_in_at,
                checked_out_at,
                GREATEST(
                    0,
                    FLOOR(EXTRACT(EPOCH FROM (checked_out_at - checked_in_at)) / 60)
                )::int AS minutes_read
        """, (event_timestamp.replace(tzinfo=None), session_id))

        updated_session = cursor.fetchone()

        # Insert reading logs — one row per book
        # ON CONFLICT DO NOTHING: safe to retry if PWA sends duplicate offline-queued checkout
        books_inserted = []
        for book in books:
            cursor.execute("""
                INSERT INTO reading_logs (session_id, child_id, librarian_id, book_title, book_genre, notes, client_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (session_id, book_title, client_id) DO NOTHING
                RETURNING id, book_title, book_genre
            """, (
                session_id,
                child_id,
                librarian_id,
                book['book_title'],
                book['book_genre'],
                book.get('notes'),
                client_id
            ))

            result = cursor.fetchone()
            if result:
                books_inserted.append({
                    'id': str(result[0]),
                    'book_title': result[1],
                    'book_genre': result[2]
                })

        # Insert outbox (canonical envelope + payload)
        # books here uses the normalized version (notes not librarian_notes) for Bronze consistency
        outbox_payload = {
            "envelope": {
                "event_id": event_id,
                "event_type": "checkout",
                "event_timestamp": event_timestamp.isoformat(),
                "source_system": "jlf-pwa-lambda",
                "schema_version": "1.0",
                "partition_date": event_timestamp.strftime("%Y-%m-%d")
            },
            "payload": {
                "session_id": str(updated_session[0]),
                "child_id": str(updated_session[1]),
                "branch_id": str(updated_session[2]),
                "librarian_id": str(librarian_id),
                "checked_in_at": updated_session[3].isoformat(),
                "checked_out_at": updated_session[4].isoformat(),
                "minutes_read": int(updated_session[5]),
                "books": books,  # normalized, always uses notes field
                "client_id": str(client_id)
            }
        }

        cursor.execute("""
            INSERT INTO outbox (event_id, event_type, aggregate_type, aggregate_id, payload, status)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (
            event_id,
            "checkout",
            "reading_session",
            session_id,
            json.dumps(outbox_payload),
            "pending"
        ))

        conn.commit()
        print(f"Checkout committed: session={session_id}, outbox_event={event_id}")

        return response(200, {
            'session': {
                'id': str(updated_session[0]),
                'child_id': str(updated_session[1]),
                'checked_in_at': updated_session[3].isoformat(),
                'checked_out_at': updated_session[4].isoformat(),
                'minutes_read': int(updated_session[5])
            },
            'books_logged': books_inserted,
            'message': f'Checked out with {len(books_inserted)} book(s) logged'
        })

    except Exception as e:
        conn.rollback()
        print(f"Checkout failed: {e}")
        return response(500, {'error': str(e)})

    finally:
        cursor.close()


# ============================================================
# CONSENT & SAFEGUARDING HANDLERS
# Added 2026-02-21. Required before real children's data enters system.
# Design principles:
#   - consent_records is append-only (never UPDATE, always INSERT new row)
#   - current consent = most recent row per child_id
#   - anonymisation scrubs PII but keeps the shell record for audit trail
#   - anonymise endpoint restricted to coordinator/admin roles only
# ============================================================

def handle_register_child(event, cursor, librarian, conn):
    """
    POST /children/register
    Registers a new child and records their initial consent at the same time.
    program_participation consent is required — the API blocks registration without it.
    paper_form_signed_date is required — the physical form is the legal record of consent;
    this field timestamps when the guardian signed it at the branch.
    """
    body = json.loads(event.get('body') or '{}')

    # Resolve librarian early — needed for both the children insert and consent_records insert
    librarian_id = resolve_librarian_id(cursor, librarian.get('cognito_sub'))
    if not librarian_id:
        return response(403, {'error': 'No librarian mapping found for authenticated Cognito user'})

    required = ['first_name', 'last_name', 'date_of_birth',
                'school', 'parish', 'guardian_name', 'guardian_contact', 'consent']
    for f in required:
        if f not in body:
            return response(422, {'error': f'Missing required field: {f}'})

    consent = body['consent']

    # Hard block — cannot register a child without program_participation consent
    if not consent.get('program_participation'):
        return response(422, {'error': 'program_participation consent is required to register a child.'})

    if not consent.get('paper_form_signed_date'):
        return response(422, {'error': 'paper_form_signed_date is required.'})

    try:
        # branch_id is derived from the librarian's own branch — not passed by client.
        # This prevents a librarian from registering a child to a different branch.
        cursor.execute("""
            INSERT INTO children
              (first_name, last_name, date_of_birth, school, parish,
               guardian_name, guardian_phone, branch_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s,
              (SELECT branch_id FROM librarians WHERE id = %s))
            RETURNING id
        """, (
            body['first_name'], body['last_name'], body['date_of_birth'],
            body['school'], body['parish'],
            body['guardian_name'], body.get('guardian_contact') or body.get('guardian_phone'),
            librarian_id
        ))
        child_id = cursor.fetchone()[0]

        # Insert initial consent record alongside the child registration.
        # program_participation is always True here (enforced above).
        cursor.execute("""
            INSERT INTO consent_records
              (child_id, recorded_by_librarian_id,
               program_participation, jls_conversation, public_recognition, photo_video,
               paper_form_signed_date, notes)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            child_id, librarian_id, True,
            bool(consent.get('jls_conversation', False)),
            bool(consent.get('public_recognition', False)),
            bool(consent.get('photo_video', False)),
            consent['paper_form_signed_date'],
            consent.get('notes')
        ))

        # Sync consent_recognition on children row so public queries see it immediately.
        # consent_records is the source of truth, but children.consent_recognition is
        # what the public honoree queries filter on — keep them in sync.
        cursor.execute("""
            UPDATE children
            SET consent_recognition = %s
            WHERE id = %s
        """, (bool(consent.get('public_recognition', False)), child_id))

        conn.commit()

        # Dual-write: write child dim record to S3 so dbt pipeline can resolve
        # parish and date_of_birth without manual seed updates.
        # New children appear in rankings automatically after next dbt run.
        try:
            s3 = boto3.client('s3')
            child_record = {
                'child_id': str(child_id),
                'parish': body['parish'],
                'date_of_birth': body['date_of_birth']
            }
            s3.put_object(
                Bucket='jlf-data-bronze-dev',
                Key=f'children_dim/{child_id}.json',
                Body=json.dumps(child_record),
                ContentType='application/json'
            )
        except Exception as s3_err:
            print(f'WARNING: children_dim S3 write failed: {s3_err}')

        return response(201, {
            'child_id': str(child_id),
            'message': 'Child registered successfully.',
            'consent_recorded': True
        })

    except Exception as e:
        conn.rollback()
        return response(500, {'error': str(e)})


def handle_get_consent(event, cursor, librarian, conn):
    """
    GET /children/{id}/consent
    Returns the current consent status for a child.
    Branch check ensures a librarian can only view children in their own branch.
    """
    child_id = path_id(event)
    librarian_id = resolve_librarian_id(cursor, librarian.get('cognito_sub'))

    # Branch-scoped access check — librarians can only see their own branch's children
    cursor.execute("""
        SELECT c.id FROM children c
        JOIN librarians l ON l.branch_id = c.branch_id
        WHERE c.id = %s AND l.id = %s AND c.is_anonymised = FALSE
    """, (child_id, librarian_id))
    if not cursor.fetchone():
        return response(404, {'error': 'Child not found or not in your branch.'})

    consent = get_current_consent(cursor, child_id)
    if not consent:
        return response(404, {'error': 'No consent record found for this child.'})

    return response(200, consent)


def handle_update_consent(event, cursor, librarian, conn):
    """
    POST /children/{id}/consent
    Records a consent update for an existing child.
    Always inserts a new consent_records row — never updates existing rows.
    This preserves full consent history for audit purposes.
    If a guardian changes their mind (grants or withdraws optional categories),
    the librarian records a new row with updated values and the new paper form date.
    Withdrawing program_participation must go through /anonymise — not here.
    """
    child_id = path_id(event)
    librarian_id = resolve_librarian_id(cursor, librarian.get('cognito_sub'))
    body = json.loads(event.get('body') or '{}')
    consent = body.get('consent', {})

    if not consent.get('paper_form_signed_date'):
        return response(422, {'error': 'paper_form_signed_date is required.'})

    # Withdrawing program_participation is a destructive action — route it through anonymise
    if consent.get('program_participation') is False:
        return response(422, {'error': 'To withdraw program_participation consent, use POST /children/{id}/anonymise.'})

    # Branch-scoped access check
    cursor.execute("""
        SELECT c.id FROM children c
        JOIN librarians l ON l.branch_id = c.branch_id
        WHERE c.id = %s AND l.id = %s AND c.is_anonymised = FALSE
    """, (child_id, librarian_id))
    if not cursor.fetchone():
        return response(404, {'error': 'Child not found or not in your branch.'})

    # Fall back to current values for any category not explicitly provided.
    # This means a partial update (e.g. only changing photo_video) won't accidentally
    # reset the other categories to False.
    current = get_current_consent(cursor, child_id) or {}

    try:
        cursor.execute("""
            INSERT INTO consent_records
              (child_id, recorded_by_librarian_id,
               program_participation, jls_conversation, public_recognition, photo_video,
               paper_form_signed_date, notes)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            child_id, librarian_id,
            consent.get('program_participation', current.get('program_participation', True)),
            bool(consent.get('jls_conversation', current.get('jls_conversation', False))),
            bool(consent.get('public_recognition', current.get('public_recognition', False))),
            bool(consent.get('photo_video', current.get('photo_video', False))),
            consent['paper_form_signed_date'],
            consent.get('notes')
        ))

        # Sync consent_recognition on children row to match the new consent record.
        new_public_recognition = bool(consent.get('public_recognition', current.get('public_recognition', False)))
        cursor.execute("""
            UPDATE children
            SET consent_recognition = %s
            WHERE id = %s
        """, (new_public_recognition, child_id))

        conn.commit()
        return response(200, {'message': 'Consent updated.', 'child_id': str(child_id)})
    except Exception as e:
        conn.rollback()
        return response(500, {'error': str(e)})


def handle_anonymise_child(event, cursor, librarian, conn):
    """
    POST /children/{id}/anonymise
    Restricted to coordinator and admin roles only.
    Scrubs all PII from the children row and writes an audit log entry.
    This is the correct way to handle full consent withdrawal (program_participation = False).

    Why soft delete instead of hard delete:
    Deleting the row entirely removes the audit trail. We'd lose the ability to answer
    'was this child ever in the system?' or 'was their data ever shared?' — questions
    that matter in a safeguarding review. Soft anonymisation keeps the shell record
    with no identifiable data attached, satisfying GDPR's right to erasure while
    preserving the audit trail.

    This action is irreversible via the API. Database-level recovery requires a DBA.
    """
    child_id = path_id(event)
    librarian_id = resolve_librarian_id(cursor, librarian.get('cognito_sub'))
    body = json.loads(event.get('body') or '{}')
    reason = body.get('reason', '')

    # Role check — only coordinator or admin may anonymise
    cursor.execute("SELECT role FROM librarians WHERE id = %s", (librarian_id,))
    row = cursor.fetchone()
    if not row or row[0] not in ('coordinator', 'admin'):
        return response(403, {'error': 'Only coordinators and admins may anonymise child records.'})

    cursor.execute("SELECT id, is_anonymised FROM children WHERE id = %s", (child_id,))
    child = cursor.fetchone()
    if not child:
        return response(404, {'error': 'Child not found.'})
    if child[1]:
        return response(409, {'error': 'Child is already anonymised.'})

    try:
        # Scrub all PII fields. is_anonymised flag prevents the record showing up in any queries.
        cursor.execute("""
            UPDATE children SET
              first_name = 'ANON',
              last_name = 'ANON',
              date_of_birth = NULL,
              school = NULL,
              guardian_name = NULL,
              guardian_contact = NULL,
              is_anonymised = TRUE,
              anonymised_at = NOW(),
              anonymised_by_librarian_id = %s
            WHERE id = %s
        """, (librarian_id, child_id))

        # Write audit log — this is why we don't hard delete.
        # anonymisation_log has no FK on child_id intentionally,
        # so the log entry survives even if the children row is later fully removed.
        cursor.execute("""
            INSERT INTO anonymisation_log (child_id, triggered_by_librarian_id, reason)
            VALUES (%s, %s, %s)
        """, (child_id, librarian_id, reason))

        conn.commit()
        return response(200, {
            'message': 'Child record anonymised. This action cannot be undone via the API.',
            'child_id': str(child_id)
        })
    except Exception as e:
        conn.rollback()
        return response(500, {'error': str(e)})


def handle_get_me(event, cursor, librarian, conn):
    """
    GET /librarians/me
    Returns the authenticated librarian's profile including branch_id.
    The PWA uses this at login to replace the hardcoded BRANCH_ID constant.
    """
    librarian_id = resolve_librarian_id(cursor, librarian.get('cognito_sub'))
    if not librarian_id:
        return response(403, {'error': 'No librarian mapping found.'})

    cursor.execute("""
        SELECT l.id, l.first_name, l.last_name, l.email, l.branch_id, l.role,
               lb.name AS branch_name, lb.parish AS branch_parish
        FROM librarians l
        JOIN library_branches lb ON lb.id = l.branch_id
        WHERE l.id = %s
    """, (librarian_id,))
    row = cursor.fetchone()
    if not row:
        return response(404, {'error': 'Librarian not found.'})

    return response(200, {
        'id': str(row[0]),
        'first_name': row[1],
        'last_name': row[2],
        'email': row[3],
        'branch_id': str(row[4]),
        'role': row[5],
        'branch_name': row[6],
        'branch_parish': row[7]
    })


def handle_policy_ack(event, cursor, librarian, conn):
    """
    POST /librarians/policy-ack
    Records that a librarian has read and accepted the current safeguarding policy.
    Uses ON CONFLICT DO NOTHING so it's safe to call multiple times (idempotent).
    The PWA calls this once when the librarian clicks confirm on the policy screen.
    """
    librarian_id = resolve_librarian_id(cursor, librarian.get('cognito_sub'))
    if not librarian_id:
        return response(403, {'error': 'No librarian mapping found.'})

    body = json.loads(event.get('body') or '{}')
    if not body.get('acknowledged'):
        return response(422, {'error': 'acknowledged must be true.'})

    try:
        cursor.execute("""
            INSERT INTO policy_acknowledgments (librarian_id, policy_version)
            VALUES (%s, %s)
            ON CONFLICT (librarian_id, policy_version) DO NOTHING
        """, (librarian_id, CURRENT_POLICY_VERSION))
        conn.commit()
        return response(200, {
            'message': 'Policy acknowledged.',
            'policy_version': CURRENT_POLICY_VERSION
        })
    except Exception as e:
        conn.rollback()
        return response(500, {'error': str(e)})


def handle_get_policy_ack(event, cursor, librarian, conn):
    """
    GET /librarians/me/policy-ack
    Checks whether the current librarian has acknowledged the active policy version.
    The PWA calls this right after login. If acknowledged is False, the PWA redirects
    to the policy screen before allowing access to any other features.
    """
    librarian_id = resolve_librarian_id(cursor, librarian.get('cognito_sub'))
    if not librarian_id:
        return response(403, {'error': 'No librarian mapping found.'})

    acknowledged = check_policy_acknowledged(cursor, librarian_id)
    return response(200, {
        'acknowledged': acknowledged,
        'policy_version': CURRENT_POLICY_VERSION
    })


# ============================================================
# UTILITIES
# ============================================================

def path_id(event):
    """
    Extract the {id} UUID segment from paths like /children/{id}/consent.
    Path structure: /children/{id}/consent -> parts = ['children', '{id}', 'consent']
    So parts[1] is always the UUID we want.
    """
    path = event.get('path') or event.get('requestContext', {}).get('http', {}).get('path', '')
    parts = path.strip('/').split('/')
    return parts[1] if len(parts) >= 2 else None


def response(status_code, body):
    """Standard response wrapper — ensures CORS headers on every response."""
    return {
        'statusCode': status_code,
        'headers': {
            'Content-Type': 'application/json',
            'Access-Control-Allow-Origin': '*',
            'Access-Control-Allow-Headers': 'Content-Type,Authorization',
            'Access-Control-Allow-Methods': 'GET,POST,OPTIONS'
        },
        'body': json.dumps(body)
    }
