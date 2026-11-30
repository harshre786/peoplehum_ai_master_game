"""Turns parser output (which may contain the player's own words) into canonical actions with world IDs.

The model *extracts* intent; this deterministic code *resolves* names. That split keeps the model's job
small and makes ambiguity detection (FR-13) testable: if "the lamp" could mean two visible items, we ask.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .engine import DOOR_WORDS, Action
from .state import GameState
from .world import DIRECTION_ALIASES, DIRECTIONS, World, norm_text

STOP = {"the", "a", "an", "some", "my", "your", "his", "her", "their", "this", "that", "these", "those", "to",
        "of", "on", "with", "please", "one", "thing", "little", "old", "piece", "at", "into", "in"}
PRONOUNS = {"it", "that", "this", "them", "one", "thing", "item", "stuff"}
ORDINALS = {"first": 0, "1": 0, "second": 1, "2": 1, "third": 2, "3": 2, "former": 0, "latter": 1}


def toks(s: str) -> set[str]:
    return {t for t in norm_text(s).split() if t not in STOP}


@dataclass
class Clarification:
    question: str
    index: int
    field: str
    options: list[str] = field(default_factory=list)


def _phrase_in(phrase: str, text: str) -> bool:
    return bool(phrase) and re.search(rf"\b{re.escape(phrase)}\b", text) is not None


class Resolver:
    def __init__(self, world: World):
        self.w = world

    # ------------------------------------------------------------- generic matching
    def match_items(self, mention: str, scope: list[str]) -> list[str]:
        m = norm_text(mention)
        if m in self.w.items and m.replace(" ", "_") in scope:
            return [m]
        mid = m.replace(" ", "_")
        if mid in scope:
            return [mid]
        exact = [i for i in scope if m in self.w.items[i].names()]
        if exact:
            return exact
        mt = toks(mention)
        if not mt:
            return []
        return [i for i in scope if any(mt <= toks(n) for n in self.w.items[i].names())]

    def direction(self, text: str | None) -> str | None:
        if not text:
            return None
        t = norm_text(text)
        t = re.sub(r"^(go|head|walk|move|run|climb)\s+", "", t)
        t = t.replace("the ", "").strip()
        if t in DIRECTIONS:
            return t
        if t in DIRECTION_ALIASES:
            return DIRECTION_ALIASES[t]
        if t in ("back", "return", "back again", "previous"):
            return "back"
        return None

    def room(self, text: str | None, s: GameState) -> str | None:
        if not text:
            return None
        t = norm_text(text)
        if t.replace(" ", "_") in self.w.rooms:
            return t.replace(" ", "_")
        mt = toks(text) - {"room", "go", "back"}
        sk = self.w.shopkeeper
        if sk and mt & ({"shop", "store", "counter"} | toks(sk.name)):
            return sk.room
        if not mt:
            return None
        hits = [rid for rid, r in self.w.rooms.items() if mt <= (toks(r.name) | toks(rid))]
        if len(hits) > 1:
            adjacent = set(self.w.rooms[s.room].exits.values())
            hits = [h for h in hits if h in adjacent] or hits
        return hits[0] if hits else None

    # ------------------------------------------------------------- scopes
    def _room_items(self, s: GameState) -> list[str]:
        return list(s.room_items.get(s.room, []))

    def _in_shop(self, s: GameState) -> bool:
        return bool(self.w.shopkeeper and self.w.shopkeeper.room == s.room)

    def _resolve(self, mention: Any, scope: list[str], prefer: list[str], s: GameState, raw_text: str,
                 index: int, fld: str, verb: str, skip_ambiguity: bool = False) -> tuple[Any, Clarification | None]:
        """Returns (resolved_value, clarification). Unresolvable words pass through unchanged for the engine to reject."""
        if mention is None or str(mention).strip() == "":
            return None, None
        text = str(mention)
        if norm_text(text) in PRONOUNS:
            if s.last_item and s.last_item in scope:
                return s.last_item, None
            return None, Clarification(f"What do you mean by “{text}”?", index, fld, scope[:6])
        # Already an id?
        if text in self.w.items:
            if not skip_ambiguity:
                amb = self._text_ambiguity(text, scope, raw_text)
                if amb:
                    preferred = [o for o in amb if o in prefer]
                    if len(preferred) == 1:
                        return preferred[0], None
                    return None, self._ask(preferred or amb, index, fld)
            return text, None
        hits = self.match_items(text, scope)
        if len(hits) > 1:
            preferred = [h for h in hits if h in prefer]
            if len(preferred) == 1:
                return preferred[0], None
            return None, self._ask(preferred or hits, index, fld)
        if len(hits) == 1:
            return hits[0], None
        world_hits = self.match_items(text, list(self.w.items))
        if len(world_hits) == 1:
            return world_hits[0], None
        return text, None  # unknown thing: engine will reject it in-world

    def _text_ambiguity(self, chosen: str, scope: list[str], raw_text: str) -> list[str] | None:
        """The model picked a specific ID, but did the player's words actually single it out?

        Returns the competing options when every name the player used for `chosen` also names another
        item in scope (e.g. "take the lamp" with a tin lamp and a glass lamp both here)."""
        rt = norm_text(raw_text)
        said = [n for n in self.w.items[chosen].names() if _phrase_in(n, rt)]
        if not said:
            return None
        others = [i for i in scope if i != chosen and any(n in self.w.items[i].names() for n in said)]
        unique = [n for n in said if not any(n in self.w.items[o].names() for o in others)]
        if not others or unique:
            return None
        # If the player also explicitly named the other item(s) elsewhere, it's a list, not ambiguity.
        if all(any(_phrase_in(n, rt) and n not in self.w.items[chosen].names() for n in self.w.items[o].names()) for o in others):
            return None
        return [chosen, *others]

    def _ask(self, options: list[str], index: int, fld: str) -> Clarification:
        names = [f"the {self.w.item_name(o)}" for o in options]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]
        return Clarification(f"Which do you mean — {listed}?", index, fld, options)

    # ------------------------------------------------------------- main entry
    def resolve(self, raw_actions: list[dict[str, Any]], s: GameState, raw_text: str,
                resolved_fields: set[tuple[int, str]] | None = None) -> tuple[list[Action], Clarification | None]:
        resolved_fields = resolved_fields or set()
        out: list[Action] = []
        sim_room_items = self._room_items(s)
        inventory = list(s.inventory)
        for idx, ra in enumerate(raw_actions):
            t = ra.get("type")
            skip_item = (idx, "item") in resolved_fields
            skip_target = (idx, "target") in resolved_fields
            if t == "move":
                d = self.direction(ra.get("direction"))
                if d:
                    out.append(Action("move", {"direction": d}))
                    continue
                rid = self.room(ra.get("room") or ra.get("direction"), s)
                if rid:
                    out.append(Action("move", {"room": rid}))
                else:
                    out.append(Action("move", {"direction": norm_text(ra.get("direction") or ra.get("room") or "") or None}))
                continue
            if t == "inventory":
                out.append(Action("inventory", {}))
                continue
            if t == "talk":
                npc = ra.get("npc")
                sk = self.w.shopkeeper
                if npc is None or (sk and (norm_text(npc) in sk.names() or toks(npc) & toks(sk.name))):
                    npc = sk.id if (sk and npc is not None) else None
                out.append(Action("talk", {"npc": npc, "message": str(ra.get("message") or "")[:300]}))
                continue
            if t == "look":
                target = ra.get("target")
                if target is None or norm_text(target) in ("", "around", "room", "here", "surroundings", "area"):
                    out.append(Action("look", {}))
                    continue
                d = self.direction(target)
                if d and d != "back":
                    out.append(Action("look", {"target": d}))
                    continue
                sk = self.w.shopkeeper
                if sk and (norm_text(target) in sk.names() or toks(target) & toks(sk.name)):
                    out.append(Action("look", {"target": sk.id}))
                    continue
                scope = sim_room_items + inventory + (list(s.shop_stock) if self._in_shop(s) else [])
                val, clar = self._resolve(target, scope, sim_room_items + inventory, s, raw_text, idx, "target", "look", skip_target)
                if clar:
                    return out, clar
                if val is not None and val not in self.w.items:
                    rid = self.room(str(val), s)
                    if rid == s.room:
                        out.append(Action("look", {}))
                        continue
                out.append(Action("look", {"target": val}))
                continue
            if t in ("take", "drop", "use", "trade"):
                mode = ra.get("mode")
                if t == "take":
                    scope = sim_room_items + inventory + (list(s.shop_stock) if self._in_shop(s) else [])
                    prefer = sim_room_items
                elif t == "drop" or (t == "trade" and mode == "sell"):
                    scope, prefer = inventory, inventory
                elif t == "trade":
                    scope, prefer = list(s.shop_stock), list(s.shop_stock)
                else:  # use
                    fixtures = [i for i in sim_room_items if not self.w.items[i].portable]
                    scope = inventory + fixtures
                    room = self.w.rooms[s.room]
                    fits = [k for d, k in room.locked.items() if not s.is_unlocked(s.room, d)]
                    usable = [i for i in scope if i in self.w.mechanics.item_uses]
                    prefer = [k for k in fits if k in inventory] or usable
                mention = ra.get("item")
                if mention is None and t == "use":
                    # "unlock the door" / "unlock north": pick the carried key that fits a lock here.
                    keys_here = [k for k in prefer if k in inventory and k in self.w.key_ids()]
                    if len(keys_here) == 1:
                        mention = keys_here[0]
                        skip_item = True
                    elif ra.get("target"):
                        mention = "key"  # nothing fits: let the engine reject it in-world
                if mention is None:
                    verb = {"trade": "buy" if mode == "buy" else "sell"}.get(t, t)
                    return out, Clarification(f"What would you like to {verb}?", idx, "item", scope[:6])
                val, clar = self._resolve(mention, scope, prefer, s, raw_text, idx, "item", t, skip_item)
                if clar:
                    return out, clar
                args: dict[str, Any] = {"item": val}
                if t == "use":
                    tgt = ra.get("target")
                    if tgt is not None and str(tgt).strip():
                        d = self.direction(tgt)
                        nt = norm_text(tgt)
                        if d and d != "back":
                            args["target"] = d
                        elif nt in DOOR_WORDS or toks(tgt) & DOOR_WORDS:
                            args["target"] = "door"
                        else:
                            tscope = sim_room_items + inventory
                            rules = self.w.mechanics.item_uses.get(val, []) if isinstance(val, str) else []
                            tprefer = [r.target for r in rules if r.target]
                            tval, clar = self._resolve(tgt, tscope, tprefer, s, raw_text, idx, "target", t, skip_target)
                            if clar:
                                return out, clar
                            if tval is not None:
                                args["target"] = tval
                if t == "trade":
                    args = {"npc": self.w.shopkeeper.id if self.w.shopkeeper else ra.get("npc"), "item": val, "mode": mode}
                out.append(Action(t, args))
                # simulate simple inventory flow so "take X and drop X" resolves correctly
                if t == "take" and val in sim_room_items:
                    sim_room_items.remove(val)
                    inventory.append(val)
                elif t == "drop" and val in inventory:
                    inventory.remove(val)
                    sim_room_items.append(val)
                continue
            out.append(Action(str(t), {}))
        return out, None

    def answer_clarification(self, answer: str, options: list[str]) -> str | None:
        a = norm_text(answer)
        for word, pos in ORDINALS.items():
            if re.search(rf"\b{word}\b", a) and pos < len(options):
                return options[pos]
        hits = self.match_items(answer, options)
        if len(hits) == 1:
            return hits[0]
        # "the tin one" -> look for any distinguishing token
        at = toks(answer)
        scored = [o for o in options if at & set().union(*(toks(n) for n in self.w.items[o].names()))
                  and not all(at & set().union(*(toks(n) for n in self.w.items[x].names())) for x in options if x != o)]
        return scored[0] if len(scored) == 1 else None
