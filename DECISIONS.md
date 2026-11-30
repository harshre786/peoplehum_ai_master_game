# Key decisions

1. **The model proposes, code decides.** A pure Python rule engine is the only code that changes state; the model only converts text to actions and results to prose. An invariant checker inspects each turn. The engine is testable without any model, including a fuzz test of 18,000 random actions.

2. **Two model calls per turn, no framework.** Parser then narrator. A `talk` turn swaps in the shopkeeper prompt, never a third call. Direct `httpx` calls, no agent framework — one combined call would narrate before the rules' verdict and could claim success that never happened.

3. **Code resolves names and ambiguity.** The model may echo the player's words, but `resolver.py` maps them to IDs. If two items fit, the game asks — even if the model picked one confidently. Small models guess; code makes this repeatable and testable.

4. **Validate, repair, retry once, fall back.** JSON mode → strict schema check with gentle repair (`grab` → `take`, `buy` → `trade`) → one retry with the error → rule-based parser. Model-supplied fields like `price` are dropped. JSON-schema constrained decoding measured *worse* (85–87%) because the model omitted `item`.

5. **Grounding veto.** A move or item action runs only if the player's words support it (direction, item name, pronoun, room name). The model turned "w" and "asdf" into `move north` — a legal action the engine alone can't reject. The veto can only remove actions.

6. **`llama3.2:3b` thinking off via `reasoning_effort: "none"` + JSON mode.** `/no_think` alone produced empty `content` (7.2 s). With `reasoning_effort: "none"` and free-text mode, reasoning leaked into `content`; JSON mode fixed it (~1 s calls). `/no_think` is appended only as a fallback if the server rejects the field.

7. **Prompt chosen by benchmark, not guesswork.** Compact system prompt, inline examples with made-up items, bounded scene summary, temperature 0. Alternatives measured worse: examples as chat turns (11.5%), no examples (85.2%), reworded examples (88.5%). The shipped prompt scored 100% on the sample turns.

8. **Truthful narration in two layers.** (a) The narrator never sees the player's text — only engine facts, with failures marked `FAILED`. (b) A code guard checks the reply against real state; a failed check swaps in the deterministic template. Cost: no streaming, because the whole reply is checked first.

9. **SQLite, one commit per turn.** The turn works on a copy and writes once, after narration succeeds. A model failure returns 503 and changes nothing. If under 4 s of the 28 s budget remains, the template is used so a slow model still replies in time.

10. **World rules as data.** `world.yaml` (content) and `mechanics.yaml` (rule data) are validated at startup. Swapping a world should not mean editing code, and the model must never interpret rules.
