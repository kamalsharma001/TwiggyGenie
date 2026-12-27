/** Lightweight TTL cache + in-flight request deduplication for read-only public catalogue APIs. */

interface CacheEntry<T> {
  data: T;
  expiresAt: number;
}

const DEFAULT_TTL_MS = 60_000;
const cache = new Map<string, CacheEntry<unknown>>();
const inflight = new Map<string, Promise<unknown>>();

export async function fetchCachedJson<T>(url: string, ttlMs: number = DEFAULT_TTL_MS): Promise<T> {
  const now = Date.now();
  const hit = cache.get(url);
  if (hit && hit.expiresAt > now) {
    return hit.data as T;
  }
  const pending = inflight.get(url);
  if (pending) {
    return pending as Promise<T>;
  }
  const req = fetch(url)
    .then(async (res) => {
      if (!res.ok) {
        throw new Error(`Request failed (${res.status})`);
      }
      const data = (await res.json()) as T;
      cache.set(url, { data, expiresAt: Date.now() + ttlMs });
      return data;
    })
    .finally(() => {
      inflight.delete(url);
    });
  inflight.set(url, req);
  return req;
}

export function clearPublicCache(): void {
  cache.clear();
  inflight.clear();
}
