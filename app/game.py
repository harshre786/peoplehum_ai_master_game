"""The turn pipeline:  parse -> resolve -> rule engine -> narrate -> guard -> commit.

Atomicity (NFR-4): everything runs on a copy of the state. The copy is saved only after every step,
including narration, has succeeded. If the model is unavailable, LLMUnavailable propagates (HTTP 503)
and nothing is written.
"""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from typing import Any

from . import narrator
from .config import Settings
from .engine import Action, ActionResult, Engine
from .guard import Guard
from .hints import HELP, hint
from .invariants import check_state
from .llm import LLMClient, LLMUnavailable
from .parser import Parser, ParseResult
from .resolver import Clarification, Resolver
from .state import GameState, Store
from .turnlog import TurnLog
from .world import World

MAX_INPUT = 500
TURN_BUDGET_S = 28.0   # stay under the 30 s grading limit even with two model calls
GAME_OVER = "The tale has already ended{how}. Start a new game to play again."


class UnknownSession(KeyError):
    pass


class Game:
    def __init__(self, world: World, store: Store, log: TurnLog, settings: Settings, llm: LLMClient | None):
        self.w = world
        self.store = store
        self.log = log
        self.s = settings
        self.llm = None if settings.mock_llm else llm
        self.engine = Engine(world)
        self.resolver = Resolver(world)
        self.parser = Parser(world, self.llm, settings.mock_llm, settings.fast_path)
        self.guard = Guard(world)
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    # ------------------------------------------------------------------ sessions
    def intro_text(self, state: GameState) -> str:
        return f"{self.w.intro}\n\n{self.engine.describe_room(state)}"

    async def new_game(self, session_id: str) -> GameState:
        async with self._locks[session_id]:
            state = self.engine.new_state()
            self.log.clear(session_id)
            self.store.put(session_id, state, [{"role": "narrator", "kind": "intro", "text": self.intro_text(state)}])
            return state

    def get(self, session_id: str) -> tuple[GameState, list[dict]]:
        found = self.store.get(session_id)
        if not found:
            raise UnknownSession(session_id)
        return found

    # ------------------------------------------------------------------ turn
    async def turn(self, session_id: str, text: str) -> dict[str, Any]:
        async with self._locks[session_id]:
            return await self._turn(session_id, text)

    async def _turn(self, session_id: str, text: str) -> dict[str, Any]:
        t_start = time.perf_counter()
        before, transcript = self.get(session_id)
        text = " ".join(str(text).split())[:MAX_INPUT]
        record: dict[str, Any] = {"session_id": session_id, "turn": before.turn + 1, "ts": time.time(), "input": text,
                                  "model": "mock" if self.s.mock_llm else self.s.llm_model}

        if before.status != "playing":
            how = " in victory" if before.status == "won" else " in defeat"
            return self._response(GAME_OVER.format(how=how), [], False, before)

        state = before.clone()
        state.turn += 1
        try:
            if not text:
                return self._commit(session_id, state, before, transcript, record, text,
                                    "You wait. The fog waits with you. What will you do?", [], False, t_start)
            try:  # the whole turn, including a parser retry, must stay inside the budget
                parsed, resolved = await asyncio.wait_for(self._parse(text, state, transcript), timeout=TURN_BUDGET_S)
            except asyncio.TimeoutError as e:
                raise LLMUnavailable("model call timed out") from e
            record["parser"] = {
                "source": parsed.source, "model_ms": round(parsed.model_ms, 1), "prompt_chars": parsed.prompt_chars,
                "prompt": parsed.prompt, "raw_outputs": parsed.raw_outputs, "schema_errors": parsed.errors,
                "raw_actions": parsed.actions, "clarify": parsed.clarify, "meta": parsed.meta,
            }
            if parsed.meta:
                msg = hint(self.engine, state) if parsed.meta == "hint" else HELP
                return self._commit(session_id, state, before, transcript, record, text, msg, [], False, t_start, kind="hint")

            raw_text = state.pending["raw_text"] if state.pending else text
            if parsed.source != "clarification_answer":
                raw_text = text
                state.pending = None

            if not parsed.actions:
                if parsed.clarify:
                    state.pending = None
                    q = parsed.clarify if parsed.clarify.endswith("?") else parsed.clarify + "?"
                    return self._commit(session_id, state, before, transcript, record, text, q, [], True, t_start, kind="clarify")
                return self._commit(session_id, state, before, transcript, record, text,
                                    narrator.deflection(text, state.turn), [], False, t_start, kind="deflect")

            # ---- resolve + apply, one action at a time, against the evolving (copied) state
            t_engine = time.perf_counter()
            sim = state.clone()
            sim.pending = None
            results: list[ActionResult] = []
            for idx, raw in enumerate(parsed.actions):
                local = {(0, f) for i, f in resolved if i == idx}
                actions, clar = self.resolver.resolve([raw], sim, raw_text, local)
                if clar:
                    return self._ask(session_id, state, before, transcript, record, text, raw_text, parsed, resolved, idx, clar, t_start)
                outcome = self.engine.run(sim, actions)
                sim = outcome.state
                results.extend(outcome.results)
                if outcome.ended or any(not r.valid for r in outcome.results):
                    break
            engine_ms = (time.perf_counter() - t_engine) * 1000

            violations = check_state(self.w, sim, before, [r.action.type for r in results if r.valid])
            if violations:  # defence in depth: never commit a state that breaks a rule
                record["violations"] = violations
                results, sim = [], state
                return self._commit(session_id, sim, before, transcript, record, text,
                                    "Something strange stirs in the fog, and the moment passes. Nothing has changed.", [], False, t_start)

            narration = await self._narrate(text, results, before, sim, transcript, record, t_start)
            if sim.status != "playing":
                end = self.w.win.get("message") if sim.status == "won" else "Your strength gives out. The cold and the dark close in, and your adventure ends here."
                narration = f"{narration}\n\n{end}"
            record["engine_ms"] = round(engine_ms, 2)
            record["results"] = [{**r.to_api(), "message": r.message, "events": r.events} for r in results]
            return self._commit(session_id, sim, before, transcript, record, text, narration, results, False, t_start)
        except LLMUnavailable as e:
            record["error"] = str(e)
            record["total_ms"] = round((time.perf_counter() - t_start) * 1000, 1)
            self.log.write(record)
            raise

    async def _parse(self, text: str, state: GameState, transcript: list[dict]) -> tuple[ParseResult, set]:
        """Handles an answer to a pending clarification without a model call; otherwise parses normally."""
        p = state.pending
        if p:
            choice = self.resolver.answer_clarification(text, p.get("options") or [])
            words = text.lower().strip(" .!?").split()
            if choice is None and p.get("open") and 0 < len(words) <= 3 and words[0] not in (
                    "go", "look", "take", "drop", "use", "buy", "sell", "talk", "inventory", "hint", "no", "never", "cancel", "nothing", "n", "s", "e", "w", "u", "d"):
                choice = " ".join(w for w in words if w not in ("the", "a", "an"))
            if choice:
                actions = [dict(a) for a in p["actions"]]
                actions[p["index"]][p["field"]] = choice
                resolved = {tuple(x) for x in p.get("resolved", [])} | {(p["index"], p["field"])}
                return ParseResult(actions, source="clarification_answer"), resolved
            if words and words[0] in ("never", "cancel", "nothing", "nevermind", "no"):
                return ParseResult([], source="clarification_answer"), set()
        last_input = next((e["text"] for e in reversed(transcript) if e["role"] == "player"), None)
        return await self.parser.parse(text, state, last_input), set()

    def _ask(self, session_id: str, state: GameState, before: GameState, transcript: list[dict], record: dict,
             text: str, raw_text: str, parsed: ParseResult, resolved: set, idx: int, clar: Clarification, t_start: float) -> dict:
        """Nothing runs when we need to ask: public state stays exactly as it was."""
        state.pending = {
            "actions": parsed.actions, "index": idx, "field": clar.field, "options": clar.options, "raw_text": raw_text,
            "resolved": [list(x) for x in resolved], "open": clar.question.startswith("What"),
        }
        record["clarification"] = {"question": clar.question, "options": clar.options}
        return self._commit(session_id, state, before, transcript, record, text, clar.question, [], True, t_start,
                            kind="clarify", options=[self.w.item_name(o) for o in clar.options])

    async def _narrate(self, text: str, results: list[ActionResult], before: GameState, after: GameState,
                       transcript: list[dict], record: dict, t_start: float) -> str:
        """At most one narration call: the shopkeeper prompt for turns with talk, the narrator otherwise."""
        talk = next((r for r in results if r.valid and r.action.type == "talk"), None)
        template = narrator.template_narration(self.engine, results, after)
        info: dict[str, Any] = {"source": "template", "model_ms": 0.0}
        record["narrator"] = info

        if talk:
            said = talk.action.args.get("message") or "hello"
            history = [e["shop"] for e in transcript if e.get("shop")][-2:]
            reply_fallback = narrator.template_shop_reply(self.engine, said, after)
            template = f"{template} {reply_fallback}".strip()
            messages = narrator.shop_messages(self.engine, said, results, after, history)
            record["shop_said"] = said
        else:
            # look / inventory text is already exact and descriptive: no call needed.
            if all(r.valid and r.action.type in ("look", "inventory") for r in results):
                return template
            messages = narrator.narrator_messages(self.engine, results, after)

        if self.llm is None or not self.s.llm_narration:
            return template
        remaining = TURN_BUDGET_S - (time.perf_counter() - t_start)
        if remaining < 4:
            info["source"] = "template_budget"
            return template
        try:
            reply = await asyncio.wait_for(self.llm.chat(messages, temperature=0.7, max_tokens=220, json_mode=True), timeout=remaining)
        except asyncio.TimeoutError as e:
            raise LLMUnavailable("model call timed out") from e
        out = narrator.clean_model_text(reply.text)
        facts = narrator.build_facts(results)
        facts += "\n" + (narrator.shop_context(self.engine, after) if talk else narrator.place_line(self.engine, after))
        problems = self.guard.check(out, facts=facts, results=results, before=before, after=after, speech=bool(talk))
        info.update({"source": "model" if not problems else "template_guard", "model_ms": round(reply.ms, 1),
                     "prompt_chars": reply.prompt_chars, "prompt": messages, "raw_output": reply.raw, "guard_problems": problems})
        return template if problems else out

    def _commit(self, session_id: str, state: GameState, before: GameState, transcript: list[dict], record: dict, text: str,
                narration: str, results: list[ActionResult], clarify: bool, t_start: float, *, kind: str = "turn",
                options: list[str] | None = None) -> dict:
        if kind in ("hint", "deflect"):
            state.pending = None
        actions = [r.to_api() for r in results]
        entry: dict[str, Any] = {"role": "narrator", "kind": "clarify" if clarify else kind, "text": narration,
                                 "rejected": any(not r.valid for r in results), "actions": actions}
        if options:
            entry["options"] = options
        if record.get("shop_said"):
            entry["shop"] = {"said": record["shop_said"], "reply": narration}
        transcript = transcript + [{"role": "player", "text": text}, entry]
        self.store.put(session_id, state, transcript)
        record.update({"narration": narration, "actions": actions, "needs_clarification": clarify,
                       "state_before": before.public(), "state_after": state.public(),
                       "total_ms": round((time.perf_counter() - t_start) * 1000, 1)})
        self.log.write(record)
        return self._response(narration, actions, clarify, state)

    @staticmethod
    def _response(narration: str, actions: list[dict], clarify: bool, state: GameState) -> dict:
        return {"narration": narration, "actions": actions, "needs_clarification": clarify, "state": state.public()}
