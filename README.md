# The Tidewatch Light

A text adventure driven by a local AI model. Type anything — the model parses your words, but **code enforces every rule**.

**Demo:** [Watch on Google Drive](https://drive.google.com/file/d/1CFusIn0noEh-_eTF_KgSASs8cKybyK7n/view?usp=sharing)

<img width="1887" height="833" alt="image" src="https://github.com/user-attachments/assets/c543117b-cf79-485c-9a40-0166da365e26" />

## Setup

Requires Python 3.10+ and [Ollama](https://ollama.com).

```bash
ollama pull llama3.2:3b   # ~2.0 GB, one time
python tasks.py run 
```


Settings are in [.env.example](.env.example).

## Architecture

The model **suggests** actions. Code **decides** what happens.

| Module | Role |
|---|---|
| `app/engine.py` | Rule engine — the only code that changes state |
| `app/parser.py` | Model → JSON actions, with repair, retry, and fallback |
| `app/grounding.py` | Vetoes actions not supported by the player's words |
| `app/narrator.py` + `app/guard.py` | Narration with truthfulness checks |
| `app/invariants.py` | Rule check after every turn |
| `app/game.py` | Turn pipeline and time budget |
| `static/` | Plain HTML/CSS/JS UI, no build step |

World and rules live in [world.yaml](world.yaml) and [mechanics.yaml](mechanics.yaml).

## Eval results (`llama3.2:3b`, RTX 4070 Laptop)

| Metric | Target | Result |
|---|---|---|
| Rule violations | 0 | **0** |
| Action accuracy (62 turns) | ≥ 90% | **100%** |
| Walkthrough reaches `won` | every run | **yes (5/5)** |
| Latency p50 / p90 | < 30 s | **1.57 s / 2.24 s** |

## Known limitations

- A multi-part command can drop one clause silently.
- The guard catches item/possession/number lies but not invented scenery.
- Grounding word lists are English only.
- Single-process server; no accounts.
- Not tested on Docker, CPU-only 8 GB, macOS, Linux, or Firefox.
