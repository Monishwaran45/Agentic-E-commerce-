// The local catalog is only an offline fallback (the backend serves the real one),
// so it is served as a static file and fetched after first paint instead of blocking startup.
// `catalogData` is a shared array that is filled in place once the chunk arrives,
// so synchronous callers simply see an empty catalog until then.
export const catalogData = [];

let pending = null;

export function loadCatalog() {
  if (!pending) {
    pending = fetch(`${import.meta.env.BASE_URL}catalog.json`)
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((items) => {
        if (catalogData.length === 0) catalogData.push(...items);
        // A new array reference, so React state and memoised filters update.
        return catalogData.slice();
      })
      .catch((err) => {
        pending = null; // allow a retry later
        console.warn('Local catalog failed to load:', err.message);
        return catalogData.slice();
      });
  }
  return pending;
}
