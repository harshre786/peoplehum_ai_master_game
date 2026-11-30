"""Per-turn observability (FR-15, NFR-7): one JSON line per turn, plus a small in-memory ring for the UI."""
from __future__ import annotations

import json
import threading
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

KEEP_PER_SESSION = 100


class TurnLog:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._ring: dict[str, deque] = defaultdict(lambda: deque(maxlen=KEEP_PER_SESSION))
        self._lock = threading.Lock()

    def write(self, record: dict[str, Any]) -> None:
        with self._lock:
            self._ring[record["session_id"]].append(record)
            try:
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError:
                pass  # logging must never break a turn

    def recent(self, session_id: str, limit: int = 50) -> list[dict]:
        with self._lock:
            return list(self._ring.get(session_id, []))[-limit:]

    def clear(self, session_id: str) -> None:
        with self._lock:
            self._ring.pop(session_id, None)
