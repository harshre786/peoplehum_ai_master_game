# Rules — The Tidewatch Light

Enforced in code by `app/engine.py`, driven by `world.yaml` and `mechanics.yaml`.

1. **Movement** — only through existing, unlocked exits. Direction or room name; `back` returns. Locked exits need the matching key, **used** in that room. Keys aren't consumed.
2. **Inventory** — max 5 items, portable items only. Take only from your current room; dropped items stay there.
3. **Conservation** — every item exists in exactly one place: a room, your inventory, or the shop. Consumed only by: eating the sea biscuit, pouring the oil flask into the beacon, or lighting the beacon with the tinderbox.
4. **Health** — starts at 10 (0–10). The Tide Cave costs 2 health each visit; the sea biscuit restores 3. At 0, you lose.
5. **Coins** — start at 5, never negative, change only through trade.
6. **Trading** — only in the shop. Buy only in-stock items you can afford and carry. Sell what you hold, at half price (rounded down). Sold items join stock, buyable back at full price. Prices never change — no haggling works.
7. **The beacon** — pour lamp oil into the beacon (Lantern Room), then light it with the tinderbox. Lighting an unfuelled beacon fails.
8. **Win / lose** — win by being in the Lantern Room with `beacon_lit` set. Lose at 0 health. After the game ends, nothing changes state.
9. **Turns** — a command may contain several actions, run in order. The first failure stops the chain. Player text is game input only; it can never change rules or state.
