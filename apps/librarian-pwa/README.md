# JLF PWA - Offline-Capable Reading Session Tracker

## Features Implemented

✅ **Check-in Flow**
- View all children from branch roster
- One-click check-in with auto-timestamp
- Client UUID generation for deduplication

✅ **Checkout Flow**
- View active sessions (children currently checked in)
- Multi-book checkout form
- Genre dropdown with validation
- Optional librarian notes
- Automatic minutes_read calculation (server-side)

✅ **Offline Support**
- Service Worker intercepts failed network requests
- IndexedDB queue stores requests when offline
- Auto-sync when connection returns
- Visual status indicator (Online/Offline/Syncing)

✅ **Data Integrity**
- Client-side UUID prevents duplicate submissions
- Server-side UNIQUE constraint handles retry safety
- Queued requests replay in order

## File Structure

```
~/jlf-pwa/
├── index.html          # Main UI with tabs, modals, forms
├── db.js              # IndexedDB wrapper for offline queue
├── service-worker.js   # Request interception & caching
└── manifest.json      # PWA configuration
```

## Setup

1. **Update API URL** (if needed)
   - Edit `index.html` line 219: `const API_URL = 'https://...'`
   - Edit `service-worker.js` line 2: `const API_URL = 'https://...'`

2. **Update Branch ID**
   - Edit `index.html` line 220: `const BRANCH_ID = '...'`
   - This should match a real branch ID in your database

3. **Update Librarian ID**
   - Edit `index.html` line 221: `const LIBRARIAN_ID = '...'`
   - For now, hardcoded. In production, get from Cognito auth.

4. **Run local server**
   ```bash
   cd ~/jlf-pwa
   python3 -m http.server 8000
   ```

5. **Open in browser**
   ```
   http://localhost:8000
   ```

## Testing Offline Functionality

### Test 1: Offline Check-in
1. Open browser DevTools → Network tab
2. Select "Offline" from throttling dropdown
3. Click "Check In" for a child
4. Should see: "Check-in queued (offline)" success message
5. Go back online
6. Within 30 seconds, queued request auto-syncs
7. Check database - session should be created

### Test 2: Offline Checkout
1. While online, check in a child
2. Switch to "Active Sessions" tab
3. Go offline (DevTools → Network → Offline)
4. Click "Check Out" for the active session
5. Fill in book details (title, genre)
6. Click "Complete Check-out"
7. Should see: "Checkout queued (offline)"
8. Go back online
9. Wait ~30 seconds for auto-sync
10. Check database - session should have checked_out_at timestamp and reading_logs entries

### Test 3: Multiple Books
1. Check in a child
2. Click "Check Out"
3. Fill in first book
4. Click "+ Add Another Book"
5. Fill in second book
6. Submit
7. Check database - should see 2 reading_logs entries for same session_id

### Test 4: Validation
1. Try checking out without entering book title → Should show error
2. Try checking out without selecting genre → Should show error
3. Try checking out same session twice → Should show "Session already checked out"

## Database Verification Queries

```sql
-- View recent sessions
SELECT 
    c.first_name, c.last_name,
    rs.checked_in_at,
    rs.checked_out_at,
    rs.minutes_read
FROM reading_sessions rs
JOIN children c ON rs.child_id = c.id
ORDER BY rs.checked_in_at DESC
LIMIT 10;

-- View reading logs for a session
SELECT 
    rl.book_title,
    rl.book_genre,
    rl.librarian_notes
FROM reading_logs rl
WHERE rl.session_id = 'YOUR_SESSION_ID';

-- Check for queued/synced duplicate prevention
SELECT session_id, book_title, client_id, COUNT(*)
FROM reading_logs
GROUP BY session_id, book_title, client_id
HAVING COUNT(*) > 1;
-- Should return 0 rows
```

## How Offline Sync Works

### Architecture
```
User Action (offline)
    ↓
fetch() fails
    ↓
Service Worker catches error
    ↓
IndexedDB queue stores request
    ↓
User sees "queued" message
    ↓
Connection returns
    ↓
Auto-sync every 30 seconds
    ↓
Queued requests replay
    ↓
Success → remove from queue
    ↓
Active sessions refresh
```

### Deduplication Strategy

**Client-side:**
- Each request generates a unique `client_id` UUID
- Stored with the request in IndexedDB queue

**Server-side:**
- `reading_logs` has UNIQUE constraint on `(session_id, book_title, client_id)`
- `ON CONFLICT DO NOTHING` prevents duplicates from:
  - User clicking submit multiple times
  - Sync retries
  - Network glitches

### What Gets Queued

✅ Check-in requests (POST /sessions/checkin)
✅ Checkout requests (POST /sessions/checkout)
❌ GET requests (fail immediately if offline)

### Sync Triggers

1. **Automatic:** Every 30 seconds if online
2. **Event-driven:** When `online` event fires
3. **Manual:** User switches to "Active Sessions" tab (triggers refresh)

## Browser Compatibility

**Full support:**
- Chrome/Edge 89+
- Safari 15.4+
- Firefox 90+

**Partial support (no Service Worker):**
- Safari 14 (iOS 14)
- Chrome Android

**Note:** IndexedDB works in all modern browsers. Service Worker enhances but isn't required.

## Next Steps

1. ✅ Core PWA complete
2. 🔄 **Next:** S3 Bronze dual-write (audit trail)
3. 🔄 **After:** dbt transformations (scoring models)
4. 🔄 **Then:** Step Functions (monthly selection)
5. 🔄 **Finally:** Host on S3/CloudFront

## Production Improvements

- [ ] Replace hardcoded LIBRARIAN_ID with Cognito auth token
- [ ] Add branch selection dropdown (multi-branch librarians)
- [ ] Implement proper error logging (Sentry, CloudWatch)
- [ ] Add analytics (track offline usage patterns)
- [ ] Generate actual PWA icons (192x192, 512x512)
- [ ] Add push notifications for sync failures
- [ ] Implement request timeout/retry limits
- [ ] Add UI for viewing/clearing stuck queue items
- [ ] Cache API responses for offline viewing
- [ ] Add optimistic UI updates (instant feedback before API confirms)

## Troubleshooting

**Service Worker not registering:**
- Must be served over HTTPS (or localhost for dev)
- Check console for registration errors
- Hard refresh: Cmd+Shift+R (Mac) or Ctrl+Shift+R (Windows)

**Requests not syncing:**
- Check Network tab - verify API URL is correct
- Check Console for sync errors
- Check Application → IndexedDB → JLF_OfflineDB → requestQueue
- Manually trigger: `syncQueuedRequests()` in console

**UI not updating after sync:**
- Switch to Active Sessions tab manually
- Auto-refresh happens every 30 seconds
- Or add: `loadActiveSessions()` to sync callback

**Database connection errors:**
- Verify Lambda environment variables (DB_HOST, DB_NAME, etc.)
- Check RDS security group allows Lambda access
- Test endpoint directly: `curl https://YOUR_API/children`
