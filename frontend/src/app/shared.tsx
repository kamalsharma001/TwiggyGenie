import { useCallback, useEffect, useState } from "react";
export const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong.");
export function useLoad<T>(fn: () => Promise<T>, key: string) {
  const [data, setData] = useState<T>(); const [error, setError] = useState(""); const [n, setN] = useState(0);
  const load = useCallback(fn, [key]);
  useEffect(() => { let on = true; setError("");
    load().then((d) => on && setData(d), (e) => on && setError(msg(e))); return () => { on = false; }; }, [load, n]);
  return { data, error, setData, reload: () => setN((x) => x + 1) };
}
export function State({ data, error, retry }: { data: unknown; error: string; retry: () => void }) {
  if (error) return <p className="error" role="alert">{error} <button onClick={retry}>Try again</button></p>;
  return data ? null : <p role="status">Loading…</p>;
}
