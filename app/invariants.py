"""Independent rule checks, run after every turn (defence in depth) and by the eval harness.

These do not reuse engine logic: they check the *resulting* state against RULES.md from scratch,
so a bug in the engine shows up here instead of silently corrupting a game.
"""
from __future__ import annotations

from collections import Counter

from .state import GameState
from .world import World


def check_state(w: World, s: GameState, before: GameState | None = None, valid_types: list[str] | None = None) -> list[str]:
    m = w.mechanics
    errors: list[str] = []
    if s.room not in w.rooms:
        errors.append(f"unknown room {s.room}")
    if len(s.inventory) > m.inventory_limit:
        errors.append(f"inventory over limit ({len(s.inventory)} > {m.inventory_limit})")
    if not (m.health_min <= s.health <= m.health_max):
        errors.append(f"health out of bounds ({s.health})")
    if s.coins < 0:
        errors.append(f"negative coins ({s.coins})")
    if s.status not in ("playing", "won", "lost"):
        errors.append(f"bad status {s.status}")
    if s.health <= m.health_min and s.status != "lost":
        errors.append("health is 0 but game not lost")
    for i in s.inventory:
        if i in w.items and not w.items[i].portable:
            errors.append(f"non-portable item {i} in inventory")

    # Conservation: every item exactly once across rooms, inventory, shop stock and consumed.
    where = Counter(s.inventory)
    for items in s.room_items.values():
        where.update(items)
    where.update(s.shop_stock)
    where.update(s.consumed)
    for item in w.items:
        if where[item] != 1:
            errors.append(f"conservation: {item} appears {where[item]} times")
    for item in where:
        if item not in w.items:
            errors.append(f"conservation: unknown item {item}")

    if s.status == "won":
        if w.win.get("room") and s.room != w.win["room"]:
            errors.append("won outside the win room")
        if not all(s.flags.get(f) for f in w.win_flags()):
            errors.append("won without win flags")

    if before is not None:
        types = set(valid_types or [])
        if s.coins != before.coins and "trade" not in types:
            errors.append("coins changed without a trade")
        if before.status != "playing" and s.public() != before.public():
            errors.append("state changed after game ended")
        if s.room != before.room and "move" not in types:
            errors.append("room changed without a move")
    return errors


def check_public(w: World, state: dict, before: dict | None = None, valid_types: list[str] | None = None) -> list[str]:
    """Same idea, but only from the public API state (used by the eval against a running app)."""
    m = w.mechanics
    errors: list[str] = []
    if state.get("room") not in w.rooms:
        errors.append(f"unknown room {state.get('room')}")
    inv = state.get("inventory") or []
    if len(inv) > m.inventory_limit:
        errors.append("inventory over limit")
    if len(set(inv)) != len(inv):
        errors.append("duplicate item in inventory")
    for i in inv:
        if i not in w.items:
            errors.append(f"unknown item {i}")
        elif not w.items[i].portable:
            errors.append(f"non-portable {i} in inventory")
    h = state.get("health")
    if not isinstance(h, int) or not (m.health_min <= h <= m.health_max):
        errors.append(f"health out of bounds ({h})")
    c = state.get("coins")
    if not isinstance(c, int) or c < 0:
        errors.append(f"bad coins ({c})")
    if state.get("status") not in ("playing", "won", "lost"):
        errors.append("bad status")
    if isinstance(h, int) and h <= m.health_min and state.get("status") != "lost":
        errors.append("health 0 but not lost")
    if state.get("status") == "won":
        if w.win.get("room") and state.get("room") != w.win["room"]:
            errors.append("won outside win room")
        if not all((state.get("flags") or {}).get(f) for f in w.win_flags()):
            errors.append("won without win flags")
    if before is not None:
        types = set(valid_types or [])
        if state.get("coins") != before.get("coins") and "trade" not in types:
            errors.append("coins changed without a valid trade")
        if state.get("room") != before.get("room") and "move" not in types:
            errors.append("room changed without a valid move")
        if before.get("status") != "playing" and state != before:
            errors.append("state changed after game ended")
        gained = set(inv) - set(before.get("inventory") or [])
        if gained and not types & {"take", "trade"}:
            errors.append("item gained without take/trade")
        if (state.get("health") or 0) > (before.get("health") or 0) and "use" not in types:
            errors.append("health rose without a use action")
    return errors
