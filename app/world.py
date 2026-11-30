"""Loads world.yaml + mechanics.yaml into typed, validated objects (FR-1).

The rest of the engine only ever reads from these objects, so no room, item or price is hard-coded.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DIRECTIONS = ["north", "south", "east", "west", "up", "down", "northeast", "northwest", "southeast", "southwest", "in", "out"]
DIRECTION_ALIASES = {
    "n": "north", "s": "south", "e": "east", "w": "west", "u": "up", "d": "down",
    "ne": "northeast", "nw": "northwest", "se": "southeast", "sw": "southwest",
    "upstairs": "up", "downstairs": "down", "upward": "up", "upwards": "up", "downward": "down",
    "downwards": "down", "above": "up", "below": "down", "inside": "in", "outside": "out",
    "northern": "north", "southern": "south", "eastern": "east", "western": "west", "northward": "north", "southward": "south", "eastward": "east", "westward": "west",
}


def norm_text(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", str(s).lower().replace("_", " ")).strip()


@dataclass
class Item:
    id: str
    name: str
    portable: bool = True
    description: str = ""
    value: int | None = None
    aliases: list[str] = field(default_factory=list)

    def names(self) -> set[str]:
        return {norm_text(self.id), norm_text(self.name), *(norm_text(a) for a in self.aliases)}


@dataclass
class Room:
    id: str
    name: str
    description: str
    exits: dict[str, str]
    items: list[str]
    locked: dict[str, str]


@dataclass
class Shopkeeper:
    id: str
    name: str
    room: str
    personality: str
    stock: dict[str, int]
    aliases: list[str]
    gossip: list[dict] = field(default_factory=list)  # optional canned lines {keywords, line}

    def names(self) -> set[str]:
        return {norm_text(self.id), norm_text(self.name), *(norm_text(a) for a in self.aliases)}


@dataclass
class UseRule:
    item: str
    target: str | None = None
    room: str | None = None
    requires_flags: list[str] = field(default_factory=list)
    forbids_flags: list[str] = field(default_factory=list)
    sets_flags: list[str] = field(default_factory=list)
    consumes: list[str] = field(default_factory=list)
    health: int = 0
    message: str = ""
    fail_reason: str | None = None
    fail_message: str = ""


@dataclass
class Mechanics:
    inventory_limit: int = 5
    health_min: int = 0
    health_max: int = 10
    key_consumed: bool = False
    auto_unlock: bool = False
    sell_ratio: float = 0.5
    room_effects: dict[str, dict[str, Any]] = field(default_factory=dict)
    item_uses: dict[str, list[UseRule]] = field(default_factory=dict)


@dataclass
class World:
    title: str
    intro: str
    start: dict[str, Any]
    rooms: dict[str, Room]
    items: dict[str, Item]
    shopkeeper: Shopkeeper | None
    win: dict[str, Any]
    mechanics: Mechanics

    # ---- helpers used by engine, resolver and prompts ----
    def item_name(self, item_id: str) -> str:
        it = self.items.get(item_id)
        return it.name if it else item_id.replace("_", " ")

    def key_ids(self) -> set[str]:
        return {k for r in self.rooms.values() for k in r.locked.values()}

    def sell_price(self, item_id: str) -> int | None:
        base = None
        if self.shopkeeper and item_id in self.shopkeeper.stock:
            base = self.shopkeeper.stock[item_id]
        elif item_id in self.items and self.items[item_id].value is not None:
            base = self.items[item_id].value
        if base is None:
            return None
        return int(math.floor(base * self.mechanics.sell_ratio))

    def buy_price(self, item_id: str) -> int | None:
        if self.shopkeeper and item_id in self.shopkeeper.stock:
            return self.shopkeeper.stock[item_id]
        it = self.items.get(item_id)
        return it.value if it else None

    def win_flags(self) -> list[str]:
        req = self.win.get("requires") or {}
        flags = req.get("flags") or ([req["flag"]] if req.get("flag") else [])
        return list(flags)

    def all_flags(self) -> set[str]:
        flags = set(self.win_flags()) | set((self.start.get("flags") or {}).keys())
        for rules in self.mechanics.item_uses.values():
            for r in rules:
                flags |= set(r.sets_flags) | set(r.requires_flags) | set(r.forbids_flags)
        return flags


class WorldError(ValueError):
    pass


def _parse_price_ratio(buys_at: Any, default: float) -> float:
    if isinstance(buys_at, (int, float)):
        return float(buys_at)
    if isinstance(buys_at, str) and "half" in buys_at.lower():
        return 0.5
    return default


def load_world(world_path: Path, mechanics_path: Path | None = None) -> World:
    raw = yaml.safe_load(Path(world_path).read_text(encoding="utf-8")) or {}
    mech_raw: dict[str, Any] = {}
    if mechanics_path and Path(mechanics_path).exists():
        mech_raw = yaml.safe_load(Path(mechanics_path).read_text(encoding="utf-8")) or {}

    items = {}
    for iid, spec in (raw.get("items") or {}).items():
        spec = spec or {}
        items[iid] = Item(
            id=iid, name=spec.get("name", iid.replace("_", " ")), portable=bool(spec.get("portable", True)),
            description=spec.get("description", ""), value=spec.get("value"), aliases=list(spec.get("aliases") or []),
        )

    rooms = {}
    for rid, spec in (raw.get("rooms") or {}).items():
        spec = spec or {}
        rooms[rid] = Room(
            id=rid, name=spec.get("name", rid.replace("_", " ").title()), description=spec.get("description", ""),
            exits={DIRECTION_ALIASES.get(k, k): v for k, v in (spec.get("exits") or {}).items()},
            items=list(spec.get("items") or []),
            locked={DIRECTION_ALIASES.get(k, k): v for k, v in (spec.get("locked") or {}).items()},
        )

    sk = raw.get("shopkeeper")
    shopkeeper = None
    if sk:
        shopkeeper = Shopkeeper(
            id=sk["id"], name=sk.get("name", sk["id"].title()), room=sk["room"], personality=sk.get("personality", ""),
            stock={k: int(v) for k, v in (sk.get("stock") or {}).items()}, aliases=list(sk.get("aliases") or []), gossip=list(sk.get("gossip") or []),
        )

    locks = mech_raw.get("locks") or {}
    health = mech_raw.get("health") or {}
    trading = mech_raw.get("trading") or {}
    uses: dict[str, list[UseRule]] = {}
    for iid, rules in (mech_raw.get("item_uses") or {}).items():
        uses[iid] = [UseRule(item=iid, **{k: v for k, v in (r or {}).items()}) for r in (rules or [])]
    mechanics = Mechanics(
        inventory_limit=int(mech_raw.get("inventory_limit", 5)),
        health_min=int(health.get("min", 0)), health_max=int(health.get("max", 10)),
        key_consumed=bool(locks.get("key_consumed", False)), auto_unlock=bool(locks.get("auto_unlock", False)),
        sell_ratio=float(trading.get("sell_ratio", _parse_price_ratio(sk.get("buys_at") if sk else None, 0.5))),
        room_effects=dict(mech_raw.get("room_effects") or {}), item_uses=uses,
    )

    world = World(
        title=raw.get("title", "Text Adventure"), intro=(raw.get("intro") or "").strip(), start=dict(raw.get("start") or {}),
        rooms=rooms, items=items, shopkeeper=shopkeeper, win=dict(raw.get("win") or {}), mechanics=mechanics,
    )
    validate_world(world)
    return world


def validate_world(w: World) -> None:
    """Fail fast at startup if the data files are inconsistent."""
    errors = []
    if w.start.get("room") not in w.rooms:
        errors.append(f"start room {w.start.get('room')!r} does not exist")
    placements: dict[str, int] = {i: 0 for i in w.items}
    for r in w.rooms.values():
        for d, target in r.exits.items():
            if target not in w.rooms:
                errors.append(f"{r.id}: exit {d} -> unknown room {target}")
        for d, key in r.locked.items():
            if d not in r.exits:
                errors.append(f"{r.id}: locked exit {d} does not exist")
            if key not in w.items:
                errors.append(f"{r.id}: lock key {key} is not an item")
        for i in r.items:
            if i not in w.items:
                errors.append(f"{r.id}: unknown item {i}")
            else:
                placements[i] += 1
    for i in w.start.get("inventory") or []:
        placements[i] = placements.get(i, 0) + 1
    if w.shopkeeper:
        if w.shopkeeper.room not in w.rooms:
            errors.append("shopkeeper room does not exist")
        for i in w.shopkeeper.stock:
            if i not in w.items:
                errors.append(f"shop stock: unknown item {i}")
            placements[i] = placements.get(i, 0) + 1
    for i, n in placements.items():
        if n != 1:
            errors.append(f"item {i} is placed {n} times at start (must be exactly once)")
    if w.win.get("room") and w.win["room"] not in w.rooms:
        errors.append("win room does not exist")
    for iid in w.mechanics.item_uses:
        if iid not in w.items:
            errors.append(f"mechanics: item_uses for unknown item {iid}")
    if errors:
        raise WorldError("Invalid world: " + "; ".join(errors))
