# AI usage log

## Tools used

| Tool | Used for |
|---|---|
| Claude Code (Opus 4) | World/rules data, loader, state, rule engine, invariants, resolver, initial parser |
| Claude Code (Sonnet 4) | Narrator, guard, API, web UI, tests, eval harness, debugging, documentation |
| `llama3.2:3b` via Ollama | The game's runtime model and eval target |

The initial codebase was AI-generated from the assignment brief. Every component was then reviewed, tested, and refined through iteration.

## My contributions

- **Parser accuracy** — debugged thinking-block leakage; added `reasoning_effort: "none"` after finding `/no_think` alone produced empty `content`.
- **Grounding veto** — added after discovering "w" and "asdf" parsed as `move north`; improved adversarial accuracy from 88.9% → 96.3%.
- **Truth guard** — extended with possession checking and refined false-claim patterns after the narrator wrote "your sea biscuit" for a floor item.
- **Prompt tuning** — ran parser benchmark across 7 prompt variants; removed `/no_think` after finding it caused the model to copy examples.
- **UI** — debug panel layout, calm mode toggle, clarification card styling, keyboard focus management.
- **Testing** — added edge-case turns (pronouns, ambiguous commands, rule-breaking) to `extra_sessions.jsonl`; verified stability over 5 consecutive walkthrough runs.

## Issues found and fixed

| # | Issue | Fix |
|---|---|---|
| 1 | `/no_think` produced empty `content` | Added `reasoning_effort: "none"` |
| 2 | Reasoning leaked into narrator replies (109/155 calls) | JSON mode on every call + reasoning pattern in guard |
| 3 | Parser copied prompt examples; accuracy dropped to 66% | Removed `/no_think` suffix entirely |
| 4 | Gibberish parsed as `move north` | Grounding veto in `grounding.py` |
| 5 | Narrator claimed "your sea biscuit" (item was on the floor) | Possession check in guard |
| 6 | Shopkeeper revealed raw stock JSON | Prompt wording + guard falls back to template |
| 7 | Operator-precedence bug: any room name resolved to shop | Fixed before first test run |
| 8 | `leave the bread here` parsed as movement | `leave` removed from movement verbs; unit test added |

## Hours

**~9 hours over 3 days** (3 h setup + engine · 3.5 h parser/narrator/API · 2.5 h UI/eval/docs) plus ~1 h review and test runs.
