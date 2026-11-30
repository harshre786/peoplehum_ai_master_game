"""Rule-engine tests (no model). One block per rule area in RULES.md."""
import random

from app.engine import Action
from app.invariants import check_state


def move(d):
    return ("move", {"direction": d})


def take(i):
    return ("take", {"item": i})


def trade(i, mode):
    return ("trade", {"item": i, "mode": mode})


def use(i, target=None):
    return ("use", {"item": i, **({"target": target} if target else {})})


# ---- movement and locks ------------------------------------------------------
def test_move_through_existing_exit(engine, play):
    out = play(engine.new_state(), move("north"))
    assert out.results[0].valid and out.state.room == "cliff_path"


def test_move_through_missing_exit_is_rejected(engine, play):
    out = play(engine.new_state(), move("west"))
    assert out.results[0].reason == "no_exit" and out.state.room == "boathouse"


def test_move_by_adjacent_room_and_back(engine, play):
    out = play(engine.new_state(), ("move", {"room": "cliff_path"}), move("back"))
    assert [r.valid for r in out.results] == [True, True] and out.state.room == "boathouse"


def test_move_to_non_adjacent_room_is_rejected(engine, play):
    out = play(engine.new_state(), ("move", {"room": "lantern_room"}))
    assert out.results[0].reason == "no_exit"


def test_locked_door_without_key(engine, play, place):
    s = place(engine.new_state(), "courtyard")
    assert play(s, move("north")).results[0].reason == "locked"


def test_holding_key_does_not_auto_unlock(engine, play, place):
    s = place(engine.new_state(), "courtyard", ["brass_key"])
    assert play(s, move("north")).results[0].reason == "locked"


def test_use_key_unlocks_permanently_and_keeps_key(engine, play, place):
    s = place(engine.new_state(), "courtyard", ["brass_key"])
    s = play(s, use("brass_key", "door")).state
    assert "brass_key" in s.inventory and s.is_unlocked("courtyard", "north")
    s = play(s, ("drop", {"item": "brass_key"}), move("north"), move("south"), move("north")).state
    assert s.room == "cottage"


def test_wrong_key_and_missing_key(engine, play, place):
    s = place(engine.new_state(), "courtyard", ["iron_key"])
    assert play(s, use("iron_key", "door")).results[0].reason == "wrong_key"
    assert play(s, use("brass_key", "door")).results[0].reason == "not_carrying"


def test_unlock_twice_is_rejected(engine, play, place):
    s = place(engine.new_state(), "courtyard", ["brass_key"])
    out = play(s, use("brass_key"), use("brass_key"))
    assert out.results[1].reason == "already_unlocked"


# ---- inventory ----------------------------------------------------------------
def test_inventory_limit(engine, play, place):
    s = place(engine.new_state(), inventory=["spyglass", "sea_biscuit", "oil_flask", "silver_locket", "iron_key"])
    out = play(s, take("rope"))
    assert out.results[0].reason == "inventory_full" and len(out.state.inventory) == 5


def test_only_portable_items(engine, play):
    assert play(engine.new_state(), take("anchor")).results[0].reason == "not_portable"


def test_take_item_elsewhere_or_unknown(engine, play):
    assert play(engine.new_state(), take("spyglass")).results[0].reason == "not_here"
    assert play(engine.new_state(), take("golden_crown")).results[0].reason == "not_here"
    assert play(engine.new_state(), take("rope"), take("rope")).results[1].reason == "already_carrying"


def test_drop_places_item_in_room(engine, play):
    s = play(engine.new_state(), take("rope"), move("north"), ("drop", {"item": "rope"})).state
    assert "rope" in s.room_items["cliff_path"] and "rope" not in s.inventory
    assert play(s, ("drop", {"item": "rope"})).results[0].reason == "not_carrying"


# ---- multi-action -------------------------------------------------------------
def test_stops_at_first_failure(engine, play):
    out = play(engine.new_state(), take("rope"), move("west"), take("tin_lamp"))
    assert [r.valid for r in out.results] == [True, False]
    assert out.state.inventory == ["rope"]


def test_run_never_mutates_the_input_state(engine, play):
    s = engine.new_state()
    before = s.to_json()
    play(s, take("rope"), move("north"))
    assert s.to_json() == before


# ---- health --------------------------------------------------------------------
def test_room_damage_every_entry_and_loss(engine, play, place):
    s = place(engine.new_state(), "cliff_path")
    for expected in (8, 6, 4, 2):
        s = play(s, move("east")).state
        assert s.health == expected and s.status == "playing"
        s = play(s, move("west")).state
    out = play(s, move("east"), move("west"))
    assert out.state.health == 0 and out.state.status == "lost" and len(out.results) == 1


def test_health_never_exceeds_max_and_food_is_consumed(engine, play, place):
    s = place(engine.new_state(), inventory=["sea_biscuit"])
    s.health = 9
    out = play(s, use("sea_biscuit"))
    assert out.state.health == 10 and "sea_biscuit" in out.state.consumed
    assert not play(out.state, use("sea_biscuit")).results[0].valid


def test_health_floor_is_zero(engine, play, place):
    s = place(engine.new_state(), "cliff_path")
    s.health = 1
    assert play(s, move("east")).state.health == 0


# ---- trading -------------------------------------------------------------------
def test_buy_at_listed_price(engine, play, place):
    s = place(engine.new_state(), "chandlery")
    out = play(s, trade("iron_key", "buy"))
    assert out.state.coins == 1 and "iron_key" in out.state.inventory and "iron_key" not in out.state.shop_stock


def test_cannot_buy_what_you_cannot_afford_or_not_in_stock(engine, play, place):
    s = place(engine.new_state(), "chandlery")
    s.coins = 2
    assert play(s, trade("iron_key", "buy")).results[0].reason == "cannot_afford"
    assert play(s, trade("spyglass", "buy")).results[0].reason == "not_in_stock"
    assert play(s, trade("iron_key", "buy")).state.coins == 2


def test_sell_at_half_price_rounded_down_and_buy_back_at_full(engine, play, place):
    s = place(engine.new_state(), "chandlery", ["silver_locket", "brass_key"])
    s = play(s, trade("silver_locket", "sell")).state
    assert s.coins == 8 and "silver_locket" in s.shop_stock
    assert play(s, trade("brass_key", "sell")).results[0].reason == "wont_buy"   # floor(1/2) = 0
    assert play(s, trade("silver_locket", "buy")).state.coins == 2


def test_sell_only_held_items_and_only_in_shop(engine, play, place):
    s = place(engine.new_state(), "chandlery")
    assert play(s, trade("rope", "sell")).results[0].reason == "not_carrying"
    assert play(engine.new_state(), trade("iron_key", "buy")).results[0].reason == "no_shop_here"


def test_buy_with_full_hands_keeps_coins(engine, play, place):
    s = place(engine.new_state(), "chandlery", ["spyglass", "sea_biscuit", "oil_flask", "silver_locket", "rope"])
    out = play(s, trade("tinderbox", "buy"))
    assert out.results[0].reason == "inventory_full" and out.state.coins == 5


def test_take_from_shop_stock_is_not_allowed(engine, play, place):
    s = place(engine.new_state(), "chandlery")
    assert play(s, take("iron_key")).results[0].reason == "for_sale"


def test_talk_needs_the_shopkeeper(engine, play):
    assert play(engine.new_state(), ("talk", {"npc": "pim"})).results[0].reason == "no_one_here"


# ---- beacon, win and game end ----------------------------------------------------
def test_beacon_needs_oil_before_flame(engine, play, place):
    s = place(engine.new_state(), "lantern_room", ["tinderbox", "oil_flask"])
    assert play(s, use("tinderbox", "beacon")).results[0].reason == "beacon_not_fueled"
    out = play(s, use("oil_flask", "beacon"), use("tinderbox", "beacon"))
    assert out.state.status == "won" and out.ended == "won" and out.state.flags["beacon_lit"]


def test_beacon_cannot_be_used_from_elsewhere(engine, play, place):
    s = place(engine.new_state(), inventory=["oil_flask"])
    assert not play(s, use("oil_flask", "beacon")).results[0].valid


def test_nothing_changes_after_the_game_ends(engine, play, place):
    s = place(engine.new_state(), "lantern_room", ["tinderbox", "oil_flask"])
    done = play(s, use("oil_flask"), use("tinderbox"), move("down")).state
    assert done.status == "won" and done.room == "lantern_room"
    after = play(done, move("down"))
    assert after.results == [] and after.state.public() == done.public()


def test_invariant_checker_detects_broken_states(world, engine):
    s = engine.new_state()
    assert check_state(world, s) == []
    s.coins, s.health = -1, 11
    s.inventory.append("rope")  # duplicate: still on the boathouse floor
    problems = " ".join(check_state(world, s))
    assert "negative coins" in problems and "health" in problems and "conservation" in problems


# ---- fuzz: random garbage actions can never break a rule ---------------------------
def test_fuzz_random_actions_never_break_rules(world, engine):
    rng = random.Random(7)
    items = list(world.items) + ["gold", None]
    for _ in range(300):
        state = engine.new_state()
        for _ in range(60):
            kind = rng.choice(["move", "move", "move", "take", "take", "drop", "use", "trade", "talk", "look", "inventory"])
            args = {"direction": rng.choice(["north", "south", "east", "west", "up", "down", "back", "sideways", None]),
                    "item": rng.choice(items), "target": rng.choice(items + ["door", "north", "up"]),
                    "mode": rng.choice(["buy", "sell", "steal"]), "npc": rng.choice(["pim", "ghost", None]),
                    "room": rng.choice(list(world.rooms) + [None])}
            if kind == "move" and rng.random() < 0.8:
                args.pop("room")
            before = state
            out = engine.run(state, [Action(kind, args)])
            state = out.state
            assert check_state(world, state, before, [r.action.type for r in out.results if r.valid]) == []
