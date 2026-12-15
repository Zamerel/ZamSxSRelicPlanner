// Safe localStorage wrappers. Inlined into the page before app.js by
// build_relics_app.py and unit-tested in Node (tests/test_frontend.py).
// Browser storage can be disabled (private mode, blocked third-party storage)
// or contain corrupt JSON; none of these helpers may throw.
function createSafeStorage(getStorage = () => localStorage) {
  const storage = () => {
    try { return getStorage(); } catch { return null; }
  };
  const readStored = (key, fallback = null) => {
    try {
      const target = storage();
      if (!target) return fallback;
      const value = target.getItem(key);
      return value === null ? fallback : value;
    } catch { return fallback; }
  };
  const readStoredObject = (key, fallback) => {
    const raw = readStored(key, null);
    if (raw === null) return fallback;
    try {
      const value = JSON.parse(raw);
      return value && typeof value === 'object' && !Array.isArray(value) ? value : fallback;
    } catch { return fallback; }
  };
  const writeStored = (key, value) => {
    try { storage()?.setItem(key, value); } catch { /* storage unavailable */ }
  };
  return { readStored, readStoredObject, writeStored };
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { createSafeStorage };
}
