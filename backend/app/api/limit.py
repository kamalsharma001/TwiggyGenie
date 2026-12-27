"""Per-process sliding window keyed by route and client address."""
import time
from collections import defaultdict, deque
from collections.abc import Callable
from threading import Lock

from fastapi import HTTPException, Request

from app.api.deps import Config

hits: dict[str, deque[float]] = defaultdict(deque)
guard = Lock()

def limit(name: str) -> Callable[[Request, Config], None]:
    def check(request: Request, settings: Config) -> None:
        maximum = getattr(settings, f"{name}_per_minute")
        key = f"{name}:{request.client.host if request.client else '-'}"
        now = time.monotonic()
        with guard:
            queue = hits[key]
            while queue and queue[0] <= now - 60:
                queue.popleft()
            if len(queue) >= maximum:
                raise HTTPException(429, "too many requests", headers={"Retry-After": "60"})
            queue.append(now)
    return check
