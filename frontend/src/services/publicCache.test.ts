import { beforeEach, describe, expect, it, vi } from "vitest";
import { clearPublicCache, fetchCachedJson } from "./publicCache";

describe("fetchCachedJson", () => {
  beforeEach(() => {
    clearPublicCache();
    vi.restoreAllMocks();
  });

  it("caches responses and deduplicates concurrent in-flight requests", async () => {
    let calls = 0;
    const mockFetch = vi.fn(async () => {
      calls += 1;
      await new Promise((r) => setTimeout(r, 15));
      return new Response(JSON.stringify({ items: [1, 2, 3] }), { status: 200 });
    });
    vi.stubGlobal("fetch", mockFetch);

    const [a, b] = await Promise.all([
      fetchCachedJson<{ items: number[] }>("http://example.test/r", 5000),
      fetchCachedJson<{ items: number[] }>("http://example.test/r", 5000),
    ]);
    expect(calls).toBe(1);
    expect(a).toEqual({ items: [1, 2, 3] });
    expect(b).toEqual({ items: [1, 2, 3] });

    // Cached hit avoids another network call.
    const c = await fetchCachedJson<{ items: number[] }>("http://example.test/r", 5000);
    expect(calls).toBe(1);
    expect(c).toEqual({ items: [1, 2, 3] });
  });

  it("does not cache failed responses", async () => {
    let calls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        calls += 1;
        if (calls === 1) return new Response("err", { status: 503 });
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }),
    );

    await expect(fetchCachedJson("http://example.test/fail")).rejects.toThrow("503");
    await expect(fetchCachedJson("http://example.test/fail")).resolves.toEqual({ ok: true });
    expect(calls).toBe(2);
  });
});
