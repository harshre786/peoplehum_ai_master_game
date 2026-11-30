"""The rule engine (FR-3, FR-5, FR-6, FR-11).

Pure, deterministic code with no model involved. It receives *resolved* actions (IDs, not words),
checks each against RULES.md and the current state, applies the valid ones, and reports exactly what
happened. Every state change in the game goes through `Engine.run`.

Each action yields an `ActionResult` with:
  valid    — whether it ran
  reason   — machine-readable rejection code (None when valid)
  message  — a plain, truthful sentence used as the narrator's facts and as fallback narration
  events   — structured facts (moved, took, health change, flag set, …) for narration and the UI
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .state import GameState
from .world import DIRECTIONS, World

ACTION_TYPES = ("move", "take", "drop", "use", "talk", "trade", "look", "inventory")
DOOR_WORDS = {"door", "doors", "lock", "grate", "gate", "hatch", "way", "exit", "it"}


@dataclass
class Action:
    type: str
    args: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "args": dict(self.args)}


@dataclass
class ActionResult:
    action: Action
    valid: bool
    reason: str | None = None
    message: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)

    def to_api(self) -> dict[str, Any]:
        return {"type": self.action.type, "args": dict(self.action.args), "valid": self.valid, "reason": self.reason}


@dataclass
class TurnOutcome:
    state: GameState
    results: list[ActionResult]
    ended: str | None = None  # "won" | "lost" when this turn ended the game
    end_message: str = ""


def _ok(action: Action, message: str, *events: dict[str, Any]) -> ActionResult:
    return ActionResult(action, True, None, message, list(events))


def _no(action: Action, reason: str, message: str) -> ActionResult:
    return ActionResult(action, False, reason, message)


class Engine:
    def __init__(self, world: World):
        self.w = world
        self.m = world.mechanics

    # ------------------------------------------------------------------ public API
    def new_state(self) -> GameState:
        return GameState.new(self.w)

    def run(self, state: GameState, actions: list[Action]) -> TurnOutcome:
        """Run actions in order on a *copy* of state; stop at the first failure or when the game ends.

        The caller's state object is never mutated, so a crash or a failed later step can never leave
        state half-changed: the caller commits `outcome.state` only once the whole turn succeeded.
        """
        s = state.clone()
        results: list[ActionResult] = []
        if s.status != "playing":
            return TurnOutcome(s, results)
        for action in actions:
            handler = getattr(self, f"_do_{action.type}", None)
            if handler is None:
                res = _no(action, "unknown_action", "Nothing happens.")
            else:
                res = handler(s, action)
            results.append(res)
            if not res.valid:
                break
            item = action.args.get("item")
            if item in self.w.items:
                s.last_item = item
            ended = self._check_end(s)
            if ended:
                return TurnOutcome(s, results, ended, self._end_message(ended))
        return TurnOutcome(s, results)

    def view(self, s: GameState) -> dict[str, Any]:
        """What the player can perceive right now (used by prompts and the UI side panel)."""
        room = self.w.rooms[s.room]
        exits = []
        for d, target in room.exits.items():
            locked = d in room.locked and not s.is_unlocked(s.room, d)
            exits.append({"direction": d, "room": target, "room_name": self.w.rooms[target].name, "locked": locked})
        npc = None
        sk = self.w.shopkeeper
        if sk and sk.room == s.room:
            npc = {"id": sk.id, "name": sk.name,
                   "stock": [{"item": i, "name": self.w.item_name(i), "price": self.w.buy_price(i)} for i in s.shop_stock]}
        return {
            "room": s.room, "room_name": room.name, "description": room.description, "exits": exits,
            "items": [{"id": i, "name": self.w.item_name(i), "portable": self.w.items[i].portable} for i in s.room_items.get(s.room, [])],
            "inventory": [{"id": i, "name": self.w.item_name(i)} for i in s.inventory],
            "npc": npc, "inventory_limit": self.m.inventory_limit, "health_max": self.m.health_max,
        }

    def describe_room(self, s: GameState) -> str:
        v = self.view(s)
        parts = [f"{v['room_name']}. {v['description']}"]
        if v["items"]:
            parts.append("You see: " + ", ".join(self._a(i["name"]) for i in v["items"]) + ".")
        if v["npc"]:
            parts.append(f"{v['npc']['name']} stands behind the counter.")
        ex = [f"{e['direction']}{' (locked)' if e['locked'] else ''}" for e in v["exits"]]
        parts.append("Exits: " + ", ".join(ex) + ".")
        return " ".join(parts)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _a(name: str) -> str:
        return f"the {name}"

    def _n(self, item_id: str) -> str:
        return self.w.item_name(item_id)

    def _change_health(self, s: GameState, delta: int) -> dict[str, Any]:
        before = s.health
        s.health = max(self.m.health_min, min(self.m.health_max, s.health + int(delta)))
        return {"kind": "health", "from": before, "to": s.health, "delta": s.health - before}

    def _check_end(self, s: GameState) -> str | None:
        if s.health <= self.m.health_min:
            s.status = "lost"
            return "lost"
        win_room = self.w.win.get("room")
        if (win_room is None or s.room == win_room) and all(s.flags.get(f) for f in self.w.win_flags()):
            if win_room or self.w.win_flags():
                s.status = "won"
                return "won"
        return None

    def _end_message(self, ended: str) -> str:
        if ended == "won":
            return self.w.win.get("message", "You have won!")
        return "Your strength gives out. The cold and the dark close in, and your adventure ends here."

    def _item_here(self, s: GameState, item: str) -> bool:
        return item in s.room_items.get(s.room, [])

    def _in_shop(self, s: GameState) -> bool:
        return bool(self.w.shopkeeper and self.w.shopkeeper.room == s.room)

    def _remove_item(self, s: GameState, item: str) -> None:
        if item in s.inventory:
            s.inventory.remove(item)
        elif item in s.room_items.get(s.room, []):
            s.room_items[s.room].remove(item)

    # ------------------------------------------------------------------ actions
    def _do_move(self, s: GameState, a: Action) -> ActionResult:
        room = self.w.rooms[s.room]
        direction = a.args.get("direction")
        target_room = a.args.get("room")
        if direction == "back":
            target_room, direction = s.prev_room, None
            if not target_room:
                return _no(a, "no_exit", "You haven't come from anywhere yet.")
        if not direction and target_room:
            if target_room == s.room:
                return _no(a, "already_here", f"You are already in the {room.name}.")
            direction = next((d for d, r in room.exits.items() if r == target_room), None)
            if direction is None:
                name = self.w.rooms[target_room].name if target_room in self.w.rooms else str(target_room)
                return _no(a, "no_exit", f"You can't get to the {name} directly from here.")
        if not direction:
            return _no(a, "no_exit", "You're not sure which way to go.")
        a.args = {"direction": direction}  # canonical form
        if direction not in room.exits:
            known = direction in DIRECTIONS
            return _no(a, "no_exit", f"There is no way {direction} from here." if known else "You can't go that way.")
        if direction in room.locked and not s.is_unlocked(s.room, direction):
            key = room.locked[direction]
            if self.m.auto_unlock and key in s.inventory:
                s.unlocked.append(f"{s.room}:{direction}")
            else:
                hint = f" Your {self._n(key)} might fit." if key in s.inventory else ""
                return _no(a, "locked", f"The way {direction} is locked.{hint}")
        dest = room.exits[direction]
        s.prev_room, s.room = s.room, dest
        if dest not in s.visited:
            s.visited.append(dest)
        events = [{"kind": "moved", "from": s.prev_room, "to": dest, "direction": direction}]
        dest_name = self.w.rooms[dest].name
        article = "" if "'s " in dest_name else "the "
        msg = f"You go {direction} to {article}{dest_name}."
        effect = (self.m.room_effects.get(dest) or {}).get("on_enter") or {}
        if effect.get("health"):
            ev = self._change_health(s, effect["health"])
            events.append(ev)
            msg += " " + (effect.get("message") or f"Health {ev['delta']:+d}.")
        return _ok(a, msg, *events)

    def _do_take(self, s: GameState, a: Action) -> ActionResult:
        item = a.args.get("item")
        if item not in self.w.items:
            return _no(a, "not_here", f"You don't see any {item or 'such thing'} here.")
        if item in s.inventory:
            return _no(a, "already_carrying", f"You already have the {self._n(item)}.")
        if not self._item_here(s, item):
            if self._in_shop(s) and item in s.shop_stock:
                return _no(a, "for_sale", f"The {self._n(item)} is for sale, not for the taking.")
            return _no(a, "not_here", f"There's no {self._n(item)} here.")
        if not self.w.items[item].portable:
            return _no(a, "not_portable", f"The {self._n(item)} won't budge.")
        if len(s.inventory) >= self.m.inventory_limit:
            return _no(a, "inventory_full", f"Your hands are full — you can carry only {self.m.inventory_limit} things.")
        s.room_items[s.room].remove(item)
        s.inventory.append(item)
        return _ok(a, f"You take the {self._n(item)}.", {"kind": "took", "item": item})

    def _do_drop(self, s: GameState, a: Action) -> ActionResult:
        item = a.args.get("item")
        if item not in s.inventory:
            return _no(a, "not_carrying", f"You aren't carrying {('the ' + self._n(item)) if item in self.w.items else 'that'}.")
        s.inventory.remove(item)
        s.room_items.setdefault(s.room, []).append(item)
        return _ok(a, f"You put down the {self._n(item)}.", {"kind": "dropped", "item": item})

    def _do_use(self, s: GameState, a: Action) -> ActionResult:
        item, target = a.args.get("item"), a.args.get("target")
        if item not in self.w.items:
            return _no(a, "not_carrying", f"You don't have any {item or 'such thing'}.")
        fixture_here = self._item_here(s, item) and not self.w.items[item].portable
        if item not in s.inventory and not fixture_here:
            return _no(a, "not_carrying", f"You aren't carrying the {self._n(item)}.")

        # 1) keys and locks
        room = self.w.rooms[s.room]
        if item in self.w.key_ids():
            fits = [d for d, k in room.locked.items() if k == item]
            if target in DIRECTIONS:
                fits = [d for d in fits if d == target]
            if fits and (target is None or target in DIRECTIONS or target in DOOR_WORDS):
                closed = [d for d in fits if not s.is_unlocked(s.room, d)]
                if not closed:
                    return _no(a, "already_unlocked", f"That lock is already open.")
                d = closed[0]
                s.unlocked.append(f"{s.room}:{d}")
                if target is None or target in DOOR_WORDS:
                    a.args["target"] = d
                ev = [{"kind": "unlocked", "room": s.room, "direction": d, "item": item}]
                if self.m.key_consumed:
                    s.inventory.remove(item)
                    s.consumed.append(item)
                    ev.append({"kind": "consumed", "item": item})
                return _ok(a, f"The {self._n(item)} turns with a heavy clunk. The way {d} is unlocked.", *ev)
            if item not in self.m.item_uses:
                if room.locked and (target is None or target in DOOR_WORDS or target in DIRECTIONS):
                    return _no(a, "wrong_key", f"The {self._n(item)} doesn't fit this lock.")
                return _no(a, "no_lock_here", f"There's nothing here the {self._n(item)} would open.")

        # 2) data-driven item uses (mechanics.yaml)
        rules = self.m.item_uses.get(item, [])
        if not rules:
            return _no(a, "no_effect", f"You can't think of a way to use the {self._n(item)}" + (f" on the {self._n(target)}." if target in self.w.items else "."))
        visible = set(s.inventory) | set(s.room_items.get(s.room, []))
        if target is None:
            candidates = [r for r in rules if r.target is None] + [r for r in rules if r.target and r.target in visible]
        else:
            candidates = [r for r in rules if r.target == target or r.target is None and target in visible]
        if not candidates:
            tgt = self._n(target) if target in self.w.items else (target or "that")
            if target is None and any(r.target for r in rules):
                return _no(a, "no_target", f"There's nothing here to use the {self._n(item)} on.")
            return _no(a, "no_effect", f"Using the {self._n(item)} on the {tgt} does nothing.")
        failure: ActionResult | None = None
        for r in candidates:
            if r.room and r.room != s.room:
                failure = failure or _no(a, "wrong_place", f"That won't work here.")
                continue
            if r.target and r.target not in visible:
                failure = failure or _no(a, "target_not_here", f"There's no {self._n(r.target)} here.")
                continue
            missing = [f for f in r.requires_flags if not s.flags.get(f)]
            if missing:
                failure = failure or _no(a, r.fail_reason or "not_ready",
                                         r.fail_message or "Nothing happens — something else must be done first.")
                continue
            done = [f for f in r.forbids_flags if s.flags.get(f)]
            if done:
                failure = failure or _no(a, "already_done", "You've already done that.")
                continue
            # apply
            events: list[dict[str, Any]] = []
            if r.target and a.args.get("target") is None:
                a.args["target"] = r.target
            for f in r.sets_flags:
                s.flags[f] = True
                events.append({"kind": "flag", "flag": f})
            for c in r.consumes:
                if c in s.inventory or self._item_here(s, c):
                    self._remove_item(s, c)
                    s.consumed.append(c)
                    events.append({"kind": "consumed", "item": c})
            msg = r.message or f"You use the {self._n(item)}."
            if r.health:
                events.append(self._change_health(s, r.health))
            return _ok(a, msg, *events)
        return failure or _no(a, "no_effect", "Nothing happens.")

    def _do_talk(self, s: GameState, a: Action) -> ActionResult:
        sk = self.w.shopkeeper
        if not sk or sk.room != s.room:
            return _no(a, "no_one_here", "There's no one here to talk to.")
        npc = a.args.get("npc")
        if npc not in (None, sk.id):
            return _no(a, "no_one_here", f"There's no one called that here — only {sk.name}.")
        a.args["npc"] = sk.id
        a.args.setdefault("message", "")
        return _ok(a, f"You speak with {sk.name}.", {"kind": "talk", "npc": sk.id, "message": a.args.get("message", "")})

    def _do_trade(self, s: GameState, a: Action) -> ActionResult:
        sk = self.w.shopkeeper
        if not sk or sk.room != s.room:
            return _no(a, "no_shop_here", "There's no one here to trade with.")
        a.args["npc"] = sk.id
        item, mode = a.args.get("item"), a.args.get("mode")
        if mode not in ("buy", "sell"):
            return _no(a, "bad_trade", f"{sk.name} tilts their head, unsure whether you're buying or selling.")
        if mode == "buy":
            if item in s.inventory:
                return _no(a, "already_carrying", f"You already have the {self._n(item)}.")
            if item not in s.shop_stock:
                return _no(a, "not_in_stock", f"{sk.name} has no {self._n(item) if item else 'such thing'} for sale.")
            price = self.w.buy_price(item) or 0
            if s.coins < price:
                return _no(a, "cannot_afford", f"The {self._n(item)} costs {price} coins and you have only {s.coins}.")
            if len(s.inventory) >= self.m.inventory_limit:
                return _no(a, "inventory_full", f"Your hands are full — you can carry only {self.m.inventory_limit} things.")
            s.coins -= price
            s.shop_stock.remove(item)
            s.inventory.append(item)
            return _ok(a, f"You buy the {self._n(item)} for {price} coins.",
                       {"kind": "bought", "item": item, "price": price}, {"kind": "coins", "delta": -price, "to": s.coins})
        if item not in s.inventory:
            return _no(a, "not_carrying", f"You aren't carrying {('the ' + self._n(item)) if item in self.w.items else 'that'}.")
        price = self.w.sell_price(item)
        if not price or price <= 0:
            return _no(a, "wont_buy", f"{sk.name} has no use for the {self._n(item)}.")
        s.coins += price
        s.inventory.remove(item)
        s.shop_stock.append(item)
        return _ok(a, f"You sell the {self._n(item)} for {price} coins.",
                   {"kind": "sold", "item": item, "price": price}, {"kind": "coins", "delta": price, "to": s.coins})

    def _do_look(self, s: GameState, a: Action) -> ActionResult:
        target = a.args.get("target")
        if target in (None, "", "room", "around", s.room):
            a.args = {}
            return _ok(a, self.describe_room(s), {"kind": "look_room"})
        if target in self.w.items:
            visible = target in s.inventory or self._item_here(s, target) or (self._in_shop(s) and target in s.shop_stock)
            if not visible:
                return _no(a, "not_here", f"You don't see the {self._n(target)} here.")
            it = self.w.items[target]
            extra = ""
            if self._in_shop(s) and target in s.shop_stock:
                extra = f" It's for sale for {self.w.buy_price(target)} coins."
            return _ok(a, f"{it.description or 'Nothing special about the ' + it.name + '.'}{extra}", {"kind": "look_item", "item": target})
        sk = self.w.shopkeeper
        if sk and target == sk.id:
            if sk.room != s.room:
                return _no(a, "not_here", f"{sk.name} isn't here.")
            return _ok(a, f"{sk.name}: {sk.personality}", {"kind": "look_npc", "npc": sk.id})
        if target in DIRECTIONS:
            room = self.w.rooms[s.room]
            if target not in room.exits:
                return _no(a, "no_exit", f"There's nothing that way.")
            dest = self.w.rooms[room.exits[target]].name
            locked = target in room.locked and not s.is_unlocked(s.room, target)
            return _ok(a, f"To the {target} lies the {dest}{' — the way is locked' if locked else ''}.", {"kind": "look_dir", "direction": target})
        return _no(a, "not_here", f"You don't see any {target} here.")

    def _do_inventory(self, s: GameState, a: Action) -> ActionResult:
        a.args = {}
        if not s.inventory:
            return _ok(a, f"You are carrying nothing. You have {s.coins} coins.", {"kind": "inventory"})
        names = ", ".join(self._a(self._n(i)) for i in s.inventory)
        return _ok(a, f"You are carrying {names} ({len(s.inventory)}/{self.m.inventory_limit}), and {s.coins} coins.", {"kind": "inventory"})
