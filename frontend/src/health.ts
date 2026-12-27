export type ApiState = "ready" | "degraded" | "offline";

export async function checkApi(base: string, get: typeof fetch = fetch): Promise<ApiState> {
  try {
    const res = await get(`${base}/health/ready`, { signal: AbortSignal.timeout(5000) });
    if (res.ok) return "ready";
    return res.status === 503 ? "degraded" : "offline";
  } catch {
    return "offline";
  }
}
