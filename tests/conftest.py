from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.engine import Action, Engine  # noqa: E402
from app.world import load_world  # noqa: E402


@pytest.fixture(scope="session")
def world():
    return load_world(ROOT / "world.yaml", ROOT / "mechanics.yaml")


@pytest.fixture
def engine(world):
    return Engine(world)


@pytest.fixture
def play(engine):
    """play(state, ("move", direction="north"), ...) -> TurnOutcome"""
    def _play(state, *steps):
        return engine.run(state, [Action(t, dict(a)) for t, a in steps])
    return _play


@pytest.fixture
def place(world):
    """Move items around for a test while keeping conservation intact."""
    def _place(state, room=None, inventory=()):
        if room:
            state.room = room
        for item in inventory:
            for items in state.room_items.values():
                if item in items:
                    items.remove(item)
            if item in state.shop_stock:
                state.shop_stock.remove(item)
            if item not in state.inventory:
                state.inventory.append(item)
        return state
    return _place
