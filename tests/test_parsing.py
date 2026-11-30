"""Parser, schema repair and name resolution (no model)."""
import pytest

from app.grounding import is_grounded
from app.llm import extract_json, strip_thinking
from app.parser import RuleParser, SchemaError, build_parser_messages, validate_parsed
from app.resolver import Resolver


@pytest.fixture
def rules(world):
    return RuleParser(world)


@pytest.mark.parametrize("text,expected", [
    ("grab the rope", [("take", "rope")]),
    ("head upstairs", [("move", "up")]),
    ("leave the bread here", [("drop", "bread")]),
    ("GET THE SPYGLASS!!!", [("take", "spyglass")]),
    ("ok please could you grab the glass lamp for me", [("take", "glass lamp")]),
    ("take the rope and the tin lamp then go north", [("take", "rope"), ("take", "tin lamp"), ("move", "north")]),
    ("i wanna go north now", [("move", "north")]),
    ("what am i carrying?", [("inventory", None)]),
])
def test_rule_parser(rules, engine, text, expected):
    acts = rules.parse(text, engine.new_state()).actions
    assert [(a["type"], a.get("item") or a.get("direction")) for a in acts] == expected


def test_thinking_is_stripped_and_json_extracted():
    reply = '<think>they want {north}</think>\nSure!\n```json\n{"actions":[{"type":"inventory"}]}\n```'
    assert "north" not in strip_thinking(reply)
    assert extract_json(reply) == {"actions": [{"type": "inventory"}]}
    assert strip_thinking("<think>never closed") == ""
    assert extract_json("no json here") is None


def test_schema_repairs_synonyms_and_drops_extra_fields():
    acts, clarify = validate_parsed({"actions": [{"action": "grab", "item": "rope", "coins": 999},
                                                 {"type": "buy", "item": "iron_key", "price": 0}]})
    assert acts == [{"type": "take", "item": "rope"}, {"type": "trade", "item": "iron_key", "mode": "buy"}]
    assert clarify is None


@pytest.mark.parametrize("bad", [
    {"actions": "go north"}, {"actions": ["north"]}, {"actions": [{"type": "set_coins", "value": 99}]},
    {"actions": [{"type": "trade", "item": "iron_key"}]}, {"actions": [{"type": "move"}]},
])
def test_schema_rejects_invalid_output(bad):
    with pytest.raises(SchemaError):
        validate_parsed(bad)


def test_ambiguous_item_asks(world, engine):
    r, s = Resolver(world), engine.new_state()
    for mention in ("lamp", "tin_lamp"):  # even if the model silently picked one
        _, clar = r.resolve([{"type": "take", "item": mention}], s, "take the lamp")
        assert clar and set(clar.options) == {"tin_lamp", "glass_lamp"}


def test_specific_name_does_not_ask(world, engine):
    r, s = Resolver(world), engine.new_state()
    acts, clar = r.resolve([{"type": "take", "item": "glass lamp"}], s, "take the glass lamp")
    assert not clar and acts[0].args == {"item": "glass_lamp"}


def test_pronoun_without_antecedent_asks(world, engine):
    _, clar = Resolver(world).resolve([{"type": "take", "item": "it"}], engine.new_state(), "take it")
    assert clar


def test_clarification_answers(world):
    r, opts = Resolver(world), ["tin_lamp", "glass_lamp"]
    assert r.answer_clarification("the tin one", opts) == "tin_lamp"
    assert r.answer_clarification("second", opts) == "glass_lamp"
    assert r.answer_clarification("go north", opts) is None


def test_room_names_resolve_correctly(world, engine):
    r, s = Resolver(world), engine.new_state()
    assert r.room("the cliff path", s) == "cliff_path"
    assert r.room("keeper's cottage", s) == "cottage"
    assert r.room("the shop", s) == "chandlery"


def test_parser_prompt_stays_small(world, engine):
    s = engine.new_state()
    size = lambda: sum(len(m["content"]) for m in build_parser_messages(world, s, "x" * 2000, "y" * 2000))
    first = size()
    s.turn = 500
    s.visited = list(world.rooms)
    assert size() == first < 3500


@pytest.mark.parametrize("text,action,ok", [
    ("asdf qwer zxcv", {"type": "move", "direction": "north"}, False),
    ("grab the coil of rope", {"type": "move", "direction": "north"}, False),
    ("go west", {"type": "move", "direction": "north"}, False),
    ("climb the stairs", {"type": "move", "direction": "up"}, True),
    ("walk into the shop", {"type": "move", "room": "chandlery"}, True),
    ("how are you", {"type": "take", "item": "rope"}, False),
    ("yoink that rope", {"type": "take", "item": "rope"}, True),
    ("unlock the door", {"type": "use", "item": "brass_key", "target": "door"}, True),
])
def test_grounding_veto(world, engine, text, action, ok):
    assert is_grounded(action, text, world, engine.new_state()) is ok
