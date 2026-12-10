// db.js - IndexedDB Helper for Offline Queue + queued check-ins display

const DB_NAME = 'JLF_OfflineDB';
const DB_VERSION = 2; // <-- bump version
const STORE_NAME = 'requestQueue';
const CHECKINS_STORE = 'queuedCheckins';

let db = null;

// Initialize IndexedDB
function initDB() {
  return new Promise((resolve, reject) => {
    if (db) return resolve(db);

    const request = indexedDB.open(DB_NAME, DB_VERSION);

    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      db = request.result;
      resolve(db);
    };

    request.onupgradeneeded = (event) => {
      const database = event.target.result;

      // queued requests (for syncing)
      if (!database.objectStoreNames.contains(STORE_NAME)) {
        const objectStore = database.createObjectStore(STORE_NAME, {
          keyPath: 'id',
          autoIncrement: true,
        });
        objectStore.createIndex('timestamp', 'timestamp', { unique: false });
      }

      // queued check-ins (for UI display)
      if (!database.objectStoreNames.contains(CHECKINS_STORE)) {
        const checkinStore = database.createObjectStore(CHECKINS_STORE, {
          keyPath: 'client_id', // easy delete on sync
        });
        checkinStore.createIndex('timestamp', 'timestamp', { unique: false });
        checkinStore.createIndex('child_id', 'child_id', { unique: false }); // optional but useful
      }
    };
  });
}

// ----- requestQueue helpers -----
async function addToQueue(request) {
  const database = await initDB();
  return new Promise((resolve, reject) => {
    const tx = database.transaction([STORE_NAME], 'readwrite');
    const store = tx.objectStore(STORE_NAME);
    const req = store.add(request);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function getQueue() {
  const database = await initDB();
  return new Promise((resolve, reject) => {
    const tx = database.transaction([STORE_NAME], 'readonly');
    const store = tx.objectStore(STORE_NAME);
    const req = store.getAll();
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function removeFromQueue(id) {
  const database = await initDB();
  return new Promise((resolve, reject) => {
    const tx = database.transaction([STORE_NAME], 'readwrite');
    const store = tx.objectStore(STORE_NAME);
    const req = store.delete(id);
    req.onsuccess = () => resolve();
    req.onerror = () => reject(req.error);
  });
}

async function clearQueue() {
  const database = await initDB();
  return new Promise((resolve, reject) => {
    const tx = database.transaction([STORE_NAME], 'readwrite');
    const store = tx.objectStore(STORE_NAME);
    const req = store.clear();
    req.onsuccess = () => resolve();
    req.onerror = () => reject(req.error);
  });
}

// ----- queuedCheckins helpers -----
async function addQueuedCheckin(checkinData) {
  const database = await initDB();
  return new Promise((resolve, reject) => {
    const tx = database.transaction([CHECKINS_STORE], 'readwrite');
    const store = tx.objectStore(CHECKINS_STORE);
    const req = store.put(checkinData); // upsert by client_id
    req.onsuccess = () => resolve();
    req.onerror = () => reject(req.error);
  });
}

async function getQueuedCheckins() {
  const database = await initDB();
  return new Promise((resolve, reject) => {
    const tx = database.transaction([CHECKINS_STORE], 'readonly');
    const store = tx.objectStore(CHECKINS_STORE);
    const req = store.getAll();
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function removeQueuedCheckin(clientId) {
  const database = await initDB();
  return new Promise((resolve, reject) => {
    const tx = database.transaction([CHECKINS_STORE], 'readwrite');
    const store = tx.objectStore(CHECKINS_STORE);
    const req = store.delete(clientId);
    req.onsuccess = () => resolve();
    req.onerror = () => reject(req.error);
  });
}

async function clearQueuedCheckins() {
  const database = await initDB();
  return new Promise((resolve, reject) => {
    const tx = database.transaction([CHECKINS_STORE], 'readwrite');
    const store = tx.objectStore(CHECKINS_STORE);
    const req = store.clear();
    req.onsuccess = () => resolve();
    req.onerror = () => reject(req.error);
  });
}

// Initialize on load
initDB().catch((err) => console.error('Failed to initialize IndexedDB:', err));

// expose helpers globally for index.html
window.addToQueue = addToQueue;
window.getQueue = getQueue;
window.removeFromQueue = removeFromQueue;
window.clearQueue = clearQueue;

window.addQueuedCheckin = addQueuedCheckin;
window.getQueuedCheckins = getQueuedCheckins;
window.removeQueuedCheckin = removeQueuedCheckin;
window.clearQueuedCheckins = clearQueuedCheckins;
