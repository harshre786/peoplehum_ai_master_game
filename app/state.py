"""Game state and its persistence (FR-2).

`GameState` holds everything the rules need. Only `public()` is exposed through the API contract;
the rest (where every item is, which doors are open, pending clarifications) is engine-internal.
State is stored per session_id in SQLite, so it survives an app restart.
"""
from __future__ import annotations

import copy
import json
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .world import World

TRANSCRIPT_LIMIT = 400


@dataclass
class GameState:
    room: str
    inventory: list[str]
    health: int
    coins: int
    flags: dict[str, bool] = field(default_factory=dict)
    status: str = "playing"  # playing | won | lost
    # ---- internal ----
    room_items: dict[str, list[str]] = field(default_factory=dict)
    shop_stock: list[str] = field(default_factory=list)
    unlocked: list[str] = field(default_factory=list)  # "room:direction"
    consumed: list[str] = field(default_factory=list)
    prev_room: str | None = None
    last_item: str | None = None
    turn: int = 0
    pending: dict[str, Any] | None = None  # clarification context
    visited: list[str] = field(default_factory=list)

    @classmethod
    def new(cls, world: World) -> "GameState":
        s = world.start
        return cls(
            room=s["room"], inventory=list(s.get("inventory") or []), health=int(s.get("health", 10)),
            coins=int(s.get("coins", 0)), flags=dict(s.get("flags") or {}),
            room_items={rid: list(r.items) for rid, r in world.rooms.items()},
            shop_stock=list(world.shopkeeper.stock.keys()) if world.shopkeeper else [],
            visited=[s["room"]],
        )

    def public(self) -> dict[str, Any]:
        return {
            "room": self.room, "inventory": list(self.inventory), "health": self.health,
            "coins": self.coins, "flags": dict(self.flags), "status": self.status,
        }

    def clone(self) -> "GameState":
        return copy.deepcopy(self)

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, data: str) -> "GameState":
        return cls(**json.loads(data))

    def is_unlocked(self, room: str, direction: str) -> bool:
        return f"{room}:{direction}" in self.unlocked


class Store:
    """Tiny SQLite store. One row per session plus named save slots. Each write is one transaction."""

    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                  session_id TEXT PRIMARY KEY, state TEXT NOT NULL, transcript TEXT NOT NULL, updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS saves (
                  session_id TEXT NOT NULL, slot TEXT NOT NULL, state TEXT NOT NULL, transcript TEXT NOT NULL,
                  created_at REAL NOT NULL, PRIMARY KEY (session_id, slot));
                """
            )

    def get(self, session_id: str) -> tuple[GameState, list[dict]] | None:
        with self._lock:
            row = self._conn.execute("SELECT state, transcript FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        if not row:
            return None
        return GameState.from_json(row[0]), json.loads(row[1])

    def put(self, session_id: str, state: GameState, transcript: list[dict]) -> None:
        transcript = transcript[-TRANSCRIPT_LIMIT:]
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions(session_id, state, transcript, updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET state=excluded.state, transcript=excluded.transcript, updated_at=excluded.updated_at",
                (session_id, state.to_json(), json.dumps(transcript), time.time()),
            )

    def save_slot(self, session_id: str, slot: str) -> bool:
        cur = self.get(session_id)
        if not cur:
            return False
        state, transcript = cur
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO saves(session_id, slot, state, transcript, created_at) VALUES (?,?,?,?,?)",
                (session_id, slot, state.to_json(), json.dumps(transcript), time.time()),
            )
        return True

    def list_slots(self, session_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT slot, state, created_at FROM saves WHERE session_id=? ORDER BY created_at DESC", (session_id,)
            ).fetchall()
        out = []
        for slot, st, ts in rows:
            s = json.loads(st)
            out.append({"slot": slot, "created_at": ts, "room": s["room"], "turn": s.get("turn", 0),
                        "health": s["health"], "coins": s["coins"], "status": s["status"]})
        return out

    def load_slot(self, session_id: str, slot: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT state, transcript FROM saves WHERE session_id=? AND slot=?", (session_id, slot)
            ).fetchone()
        if not row:
            return False
        self.put(session_id, GameState.from_json(row[0]), json.loads(row[1]))
        return True

    def delete_slot(self, session_id: str, slot: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM saves WHERE session_id=? AND slot=?", (session_id, slot))
