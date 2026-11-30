# Product brief — The Tidewatch Light

## Who plays it
Someone with 10–20 minutes who types naturally: "grab the lamp and head upstairs". No command syntax needed. Some will push the edges — inventing items, arguing with the shopkeeper, trying to rewrite rules. A secondary user is the developer, who can toggle the debug panel to see raw model output and engine verdicts.

## The game
A dark lighthouse, a ferry in the fog. The player explores 8 rooms, opens 2 locked passages, risks health in a freezing cave, earns coins by selling, buys two items from a chatty chandler, and lights the beacon — fuel first, then flame.

## What makes it fun and fair
- **Your own words work** — synonyms, chained actions, and pronouns are understood.
- **Failure stays in the story** — rejected moves return story prose, not error codes.
- **Rules are code** — nothing the player types or the model outputs can bend coins, health, inventory, or doors.
- **No lies** — narration is checked against engine facts. Any false claim is replaced by template text.
- **Small decisions matter** — 5 inventory slots, 5 coins, and a cave that hurts each visit.

## What was built
FastAPI server · SQLite state · rule engine (`world.yaml` + `mechanics.yaml`) · model parser with repair, retry, and fallback · name resolver with ambiguity detection · narrator and shopkeeper with truthfulness guard · web UI (story, state, debug, save/load, hint, calm mode) · mock mode · unit tests · eval harness with adversarial cases.

## What was cut

| Feature | Reason |
|---|---|
| Streaming narration | The truth guard needs the full reply before the player sees any of it |
| Long conversation memory | Keeps prompt size flat; the small model stays on task |
| Map, art, sound | Non-goals; motion can be turned off entirely |
| Agent framework | Two fixed calls don't need one; every step stays explainable |

## What's next
1. Collect real player transcripts to find failure modes beyond the author's guesses.
2. Track guard rejection rate and tune the narrator prompt to lower it.
3. Add JSON-schema constrained decoding where the model server supports it.
4. Give the shopkeeper a short memory of past deals (no power over prices).
