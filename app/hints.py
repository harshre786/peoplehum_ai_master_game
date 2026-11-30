"""Hint command (FR-17): a sensible next step, worked out from state, without giving away the solution.

No model call and no state change. Hints nudge ("explore", "someone may help"), never script the win.
"""
from __future__ import annotations

from .engine import Engine
from .state import GameState

HELP = ("Type what you want to do in your own words. You can move, take, drop, use, talk, trade, look and check your inventory, "
        "and chain several in one sentence (“take the rope and go north”). Type “hint” if you're stuck.")


def hint(engine: Engine, s: GameState) -> str:
    w = engine.w
    room = w.rooms[s.room]
    here = s.room_items.get(s.room, [])
    food = [i for i in s.inventory if any(r.health > 0 for r in w.mechanics.item_uses.get(i, []))]
    if s.health <= 4 and food:
        return f"You're looking pale. Something you're carrying, the {w.item_name(food[0])}, might restore your strength."
    for d, key in room.locked.items():
        if not s.is_unlocked(s.room, d):
            if key in s.inventory:
                return "Something you carry might fit a lock right here."
    if any(r.target and r.target in here for i in s.inventory for r in w.mechanics.item_uses.get(i, [])):
        return "Something you carry could be put to use on something in this room. Look closely at it."
    unvisited = [d for d, t in room.exits.items() if t not in s.visited and not (d in room.locked and not s.is_unlocked(s.room, d))]
    if unvisited:
        return f"You haven't explored what lies {unvisited[0]} from here yet."
    unseen_keys = [i for i in here if i in w.key_ids() and w.items[i].portable]
    if unseen_keys:
        return f"The {w.item_name(unseen_keys[0])} here looks worth keeping."
    for d, key in room.locked.items():
        if not s.is_unlocked(s.room, d):
            return f"The way {d} is locked. A key must be somewhere — someone local might know, or sell, something useful."
    sk = w.shopkeeper
    if sk and sk.room == s.room:
        sellable = [i for i in s.inventory if w.sell_price(i)]
        if s.shop_stock and sellable and s.coins < sum(w.buy_price(i) for i in s.shop_stock):
            return "Short on coins? The shop buys things you may not need. Some are worth more than others."
        return f"Have a chat with {sk.name}. Their stock may matter more than it looks."
    if any(r.target and r.target in here for rules in w.mechanics.item_uses.values() for r in rules):
        return "Whatever is in this room needs something you don't have yet. Examine it for clues."
    far = [r for r in w.rooms if r not in s.visited]
    if far:
        return "There are places you haven't seen. Retrace your steps and try every open way."
    return "You've seen every room. Think about what is still unfinished, and what it would need."
