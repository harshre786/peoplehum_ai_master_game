"""Parser-only benchmark: every labelled turn is parsed from its *correct* starting state, so one mistake
cannot cascade into the next turn. Used to compare prompt designs (see DECISIONS.md). Needs a model.

    python eval/parser_bench.py [samples|extra]
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval"))

from app.config import get_settings  # noqa: E402
from app.engine import Action, Engine  # noqa: E402
from app.llm import LLMClient  # noqa: E402
from app.parser import Parser  # noqa: E402
from app.resolver import Resolver  # noqa: E402
from app.world import load_world  # noqa: E402
from run_eval import actions_match, load_sessions  # noqa: E402


async def main(which: str) -> None:
    settings = get_settings()
    world = load_world(settings.world_path, settings.mechanics_path)
    engine, resolver, llm = Engine(world), Resolver(world), LLMClient(settings)
    parser = Parser(world, llm, mock=False, fast_path=False)
    total = good = 0
    sources: dict[str, int] = {}
    t0 = time.time()
    for sess in load_sessions(ROOT / "eval" / f"{'extra' if which == 'extra' else 'sample'}_sessions.jsonl"):
        truth, last = engine.new_state(), None
        for n, turn in enumerate(sess["turns"], 1):
            # an answer to a clarification is handled in code, not by the model
            answering = n > 1 and sess["turns"][n - 2]["needs_clarification"]
            if not answering:
                parsed = await parser.parse(turn["input"], truth, last)
                sources[parsed.source] = sources.get(parsed.source, 0) + 1
                sim, got, asked = truth.clone(), [], bool(parsed.clarify and not parsed.actions)
                for raw in parsed.actions:
                    actions, clar = resolver.resolve([raw], sim, turn["input"])
                    if clar:
                        asked, got = True, []
                        break
                    out = engine.run(sim, actions)
                    sim = out.state
                    got += [r.to_api() for r in out.results]
                    if any(not r.valid for r in out.results):
                        break
                ok = asked == turn["needs_clarification"] and actions_match(turn["expected_actions"], got)
                total += 1
                good += ok
                if not ok:
                    print(f"  x {sess['session']} #{n} {turn['input']!r} -> {parsed.actions} asked={asked}")
            for a in turn["expected_actions"]:
                out = engine.run(truth, [Action(a["type"], dict(a["args"]))])
                truth = out.state
                if a["valid"] and a["args"].get("item") in world.items:
                    truth.last_item = a["args"]["item"]
            last = turn["input"]
    await llm.aclose()
    print(f"{which}: {good}/{total} = {good / total:.1%}  sources={sources}  {time.time() - t0:.0f}s")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "samples"))
