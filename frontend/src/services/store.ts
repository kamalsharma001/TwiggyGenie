// Per-tab state that must survive a reload: the session token and unanswered operations.
// sessionStorage is cleared when the tab closes. Never localStorage.
const PREFIX = "tg:";
export function load<T>(key: string): T | undefined {
  try { const v = sessionStorage.getItem(PREFIX + key); return v ? (JSON.parse(v) as T) : undefined; } catch { return undefined; }
}
export function save(key: string, value: unknown) {
  try { if (value === undefined) sessionStorage.removeItem(PREFIX + key); else sessionStorage.setItem(PREFIX + key, JSON.stringify(value)); }
  catch { /* storage unavailable: recovery after reload is lost, nothing else */ }
}
export function clearAll() {
  try { Object.keys(sessionStorage).filter((k) => k.startsWith(PREFIX)).forEach((k) => sessionStorage.removeItem(k)); } catch { /* ignore */ }
}
