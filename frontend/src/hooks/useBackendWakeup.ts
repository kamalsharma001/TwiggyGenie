import { useCallback, useEffect, useState } from "react";
import { BASE } from "../api";

export type BackendStatus = "waking" | "ready" | "slow" | "offline";

const MAX_ATTEMPTS = 3;
const TIMEOUT_MS = 12_000;
const RETRY_DELAY_MS = 2_500;

let sessionWakePromise: Promise<BackendStatus> | null = null;
let lastStatus: BackendStatus = "waking";
const listeners = new Set<(status: BackendStatus) => void>();

function broadcast(next: BackendStatus) {
  lastStatus = next;
  listeners.forEach((fn) => fn(next));
}

async function probeOnce(): Promise<boolean> {
  try {
    const res = await fetch(`${BASE}/health/ready`, {
      cache: "no-store",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    return res.ok;
  } catch {
    return false;
  }
}

async function runWakeSequence(): Promise<BackendStatus> {
  for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt += 1) {
    if (attempt > 1) {
      broadcast("slow");
      await new Promise((r) => setTimeout(r, RETRY_DELAY_MS * (attempt - 1)));
    }
    const ok = await probeOnce();
    if (ok) {
      broadcast("ready");
      return "ready";
    }
  }
  broadcast("offline");
  return "offline";
}

/**
 * Fires GET /health/ready once per fresh landing page load to wake an idle backend.
 * Deduplicates React StrictMode double mounts and retries sensibly on cold-start delays.
 */
export function useBackendWakeup() {
  const [status, setStatus] = useState<BackendStatus>(() => lastStatus);

  useEffect(() => {
    listeners.add(setStatus);
    if (lastStatus === "ready") {
      setStatus("ready");
    } else if (!sessionWakePromise) {
      sessionWakePromise = runWakeSequence().finally(() => {
        sessionWakePromise = null;
      });
    } else {
      setStatus(lastStatus);
    }
    return () => {
      listeners.delete(setStatus);
    };
  }, []);

  const retry = useCallback(() => {
    if (sessionWakePromise) return;
    broadcast("waking");
    sessionWakePromise = runWakeSequence().finally(() => {
      sessionWakePromise = null;
    });
  }, []);

  return { status, retry };
}
