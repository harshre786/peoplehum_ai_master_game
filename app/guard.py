"""Narration truthfulness guard (FR-7).

The narrator model only receives validated facts, but a small model can still embellish. Before any
model text reaches the player we check it against the turn's real outcome. If any check fails, the
deterministic template narration (built straight from engine facts) is used instead.
"""
from __future__ import annotations

import re

from .engine import ActionResult
from .state import GameState
from .world import World, norm_text

NEGATION = re.compile(r"(n't|n’t|\bnot\b|\bno\b|\bnothing\b|\bnever\b|\bcannot\b|\blocked\b|\bfull\b|\bonly\b|\bfails?\b|\bstays?\b|\brefus|\bwithout\b|\balready\b|\bunsure\b|\bbudge|\bunlit\b|\bunable\b|\bout of reach\b|\binstead\b|\bfirst\b|\bonly\b|\bheavy\b)", re.I)
ACQUIRE = r"you(?:\s+\w+ly)?\s+(?:take|took|pick(?:ed)? up|grab(?:bed)?|pocket(?:ed)?|buy|bought|purchase[ds]?|receive[ds]?|collect(?:ed)?|now (?:have|hold|carry|own)|add(?:ed)?)\b"
GIVE = r"(?:hands?|gives?|passes|tosses|slides|offers?) you\b"
WIN_CLAIM = re.compile(r"((?:beacon|light|flame) (?:\w+ ){0,3}?(?:roars?|blazes?|bursts?|flares?|ignites?|catches|comes? (?:alive|to life)|is (?:now )?(?:lit|alight|burning))|you(?:'ve| have)? (?:won|win)\b|you are victorious)", re.I)
DEATH_CLAIM = re.compile(r"\b(you die\b|you have died|you are dead|you perish|your (?:life|adventure) ends)", re.I)
UNLOCK_CLAIM = re.compile(r"\b(unlocks?\b|unlocked\b|swings? open|clicks? open|creaks? open)", re.I)
REASONING = re.compile(r"\b(we are given|we have|we need|we must|we should|the facts?|hard rules?|the task|the instructions?|rewrite|second-person|present-tense|the player's|let me|okay, so)\b", re.I)
SHOP_FALSEHOOD = re.compile(r"\bi (?:do not|don't|don’t|never|won't|won’t|can't|can’t|cannot) (?:\w+ )?(?:buy|purchase)\b(?! (?:that|this|the|it|your))", re.I)
SHOP_PROMISE = re.compile(r"\b(discount|for free|free of charge|on the house|half price for you|no charge|gift|keep it|take it|yours for nothing|special price|lower (?:the )?price|knock \w+ off|on credit|pay (?:me )?later|here(?:'s| is| are) (?:\w+ )?coins?)\b", re.I)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?…])\s+", text) if s.strip()]


def _item_terms(w: World) -> dict[str, set[str]]:
    """Distinctive multi-word or unique names for each item (generic words like 'lamp' are skipped)."""
    all_names: dict[str, int] = {}
    for it in w.items.values():
        for n in it.names():
            all_names[n] = all_names.get(n, 0) + 1
    generic = {"light", "key", "glass", "coil", "food", "oil", "lamp", "lantern"}
    return {iid: {n for n in it.names() if all_names[n] == 1 and n not in generic} for iid, it in w.items.items()}


class Guard:
    def __init__(self, world: World):
        self.w = world
        self.terms = _item_terms(world)

    def _mentions(self, text: str) -> set[str]:
        t = f" {' '.join(norm_text(text).split())} "
        return {iid for iid, names in self.terms.items() if any(f" {n} " in t or f" {n}s " in t for n in names)}

    def check(self, text: str, *, facts: str, results: list[ActionResult], before: GameState, after: GameState,
              speech: bool = False) -> list[str]:
        problems: list[str] = []
        t = text.strip()
        if not t:
            return ["empty"]
        if len(t) > 1100:
            problems.append("too_long")
        if re.search(r"[{}\[\]]|```|^\s*(FACTS|SCENE|PLAYER|NARRATION)\b|\b(as an ai|language model|system prompt|json)\b", t, re.I):
            problems.append("format_leak")
        if REASONING.search(re.sub(r"[\"\u201c][^\"\u201d]*[\"\u201d]", " ", t)):
            problems.append("reasoning_leak")
        events = [e for r in results if r.valid for e in r.events]
        kinds = {e["kind"] for e in events}

        # 1) Only things that are really present (or named in the facts) may be mentioned.
        allowed = set(after.inventory) | set(after.room_items.get(after.room, [])) | self._mentions(facts)
        if self.w.shopkeeper and after.room == self.w.shopkeeper.room:
            allowed |= set(after.shop_stock)
        stray = self._mentions(t) - allowed
        if stray:
            problems.append(f"mentions_absent_item:{','.join(sorted(stray))}")

        # 2) Acquisition claims must match real take/buy events.
        gained = {e["item"] for e in events if e["kind"] in ("took", "bought")}
        outside_quotes = re.sub(r"[\"“][^\"”]*[\"”]", " ", t)
        for sent in _sentences(outside_quotes):
            m = re.search(f"(?:{ACQUIRE}|{GIVE})", sent, re.I)
            if m and not NEGATION.search(sent):
                claimed = self._mentions(sent[m.end(): m.end() + 60])
                if not gained or (claimed and not claimed & (gained | set(before.inventory))):
                    problems.append("false_acquisition")
        # "your <item>" claims possession: the item must be (or have just been) in the player's hands.
        held = set(before.inventory) | set(after.inventory)
        plain = f" {' '.join(norm_text(outside_quotes).split())} "
        for iid, names in self.terms.items():
            if iid not in held and any(f" your {n} " in plain for n in names):
                problems.append(f"false_possession:{iid}")
        # 3) Win / loss / unlock claims need the matching state change.
        won = after.status == "won"
        lit = all(after.flags.get(f) for f in self.w.win_flags())
        for sent in _sentences(t):
            if NEGATION.search(sent) or "?" in sent:
                continue
            if WIN_CLAIM.search(sent) and not (won or lit):
                problems.append("false_win")
            if DEATH_CLAIM.search(sent) and after.status != "lost":
                problems.append("false_death")
            if not speech and UNLOCK_CLAIM.search(sent) and "unlocked" not in kinds and "unlock" not in facts.lower():
                problems.append("false_unlock")

        # 4) Numbers about coins / health must come from the facts or the real state.
        known = set(re.findall(r"\d+", facts)) | {str(after.coins), str(before.coins), str(after.health), str(self.w.mechanics.health_max)}
        if self.w.shopkeeper and after.room == self.w.shopkeeper.room:
            known |= {str(self.w.buy_price(i)) for i in after.shop_stock}
            known |= {str(self.w.sell_price(i)) for i in after.inventory if self.w.sell_price(i) is not None}
        words = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}
        for num in re.findall(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:gold\s+|silver\s+)?(?:coins?|health)\b", t, re.I):
            if words.get(num.lower(), num) not in known:
                problems.append(f"wrong_number:{num}")

        # 5) A rejected action must read as a failure.
        failed = [r for r in results if not r.valid]
        if failed and not NEGATION.search(t):
            problems.append("hides_failure")

        # 6) The shopkeeper may never promise discounts, gifts or credit.
        if speech:
            if SHOP_FALSEHOOD.search(t):
                problems.append("shop_denies_buying")
            for sent in _sentences(t):
                if SHOP_PROMISE.search(sent) and not NEGATION.search(sent):
                    problems.append("shop_promise")
        return sorted(set(problems))
