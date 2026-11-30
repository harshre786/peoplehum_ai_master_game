"""Grounding check: a veto on model actions that nothing in the player's words supports.

Observed failure: the parser sometimes ignored the input and copied an action from its prompt examples,
e.g. gibberish -> "move north". Such an action is *legal*, so the rule engine would run it. This check
requires evidence in the player's text before a move or item action may run. It can only remove actions,
never add or change them. talk/look/inventory change nothing and are exempt.
"""
from __future__ import annotations

from typing import Any

from .state import GameState
from .world import DIRECTION_ALIASES, DIRECTIONS, World, norm_text

MOVE_WORDS = {"go", "goes", "going", "walk", "head", "heading", "run", "move", "travel", "climb", "enter", "leave", "exit",
              "return", "back", "ascend", "descend", "step", "proceed", "follow", "through", "visit", "stairs", "swim",
              "teleport", "fly", "jump", "sprint", "dash", "hurry", "wander", "out", "onward", "continue", "retreat"}
PRONOUNS = {"it", "them", "that", "this", "one", "all", "everything", "both", "same"}
FILLER = {"the", "a", "an", "of", "my", "some", "old"}


def _tokens(text: str) -> set[str]:
    toks = set(norm_text(text).split())
    return toks | {t[:-1] for t in toks if len(t) > 3 and t.endswith("s")}


def is_grounded(action: dict[str, Any], text: str, world: World, s: GameState) -> bool:
    words = _tokens(text)
    kind = action.get("type")
    if kind == "move":
        said = {DIRECTION_ALIASES.get(w, w) for w in words} & set(DIRECTIONS)
        wanted = norm_text(action.get("direction") or "")
        wanted = DIRECTION_ALIASES.get(wanted, wanted)
        if said and wanted in DIRECTIONS:
            return wanted in said or bool(words & {"back", "return"})
        if said or words & MOVE_WORDS:
            return True
        names: set[str] = set()
        for rid, room in world.rooms.items():
            names |= _tokens(room.name) | _tokens(rid)
        if world.shopkeeper:
            names |= {"shop", "store"}
        return bool(words & (names - FILLER))
    if kind in ("take", "drop", "use", "trade"):
        item = action.get("item")
        if item is None or words & PRONOUNS:
            return True
        evidence = _tokens(str(item))
        if item in world.items:
            for name in world.items[item].names():
                evidence |= _tokens(name)
        if kind == "use" and item in world.key_ids() and words & {"unlock", "open"}:
            return True
        if kind == "use" and words & {"light", "ignite", "kindle", "fuel", "fill", "eat", "drink"}:
            return True
        return bool(words & (evidence - FILLER))
    return True
