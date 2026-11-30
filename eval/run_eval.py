"""make eval — replays the sample sessions and walkthrough against the running app via /api/turn.

If no app is listening at EVAL_BASE_URL (default http://127.0.0.1:$PORT) one is started on a spare port
with a throwaway database, using the current environment (MOCK_LLM, LLM_MODEL, ...), then shut down.

Metrics (brief section 11): action accuracy, rule violations, state match, walkthrough, latency p50/p90 and
first-10 vs last-10 turns of a 60-turn session. Extra adversarial sessions are reported separately.
Writes eval_results.json.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.invariants import check_public  # noqa: E402
from app.world import load_world  # noqa: E402

EVAL = ROOT / "eval"

# 60 varied turns that never end the game, for the prompt-size / latency stability check.
LONG_CYCLE = [
    "look around", "take the rope", "go north", "take the spyglass", "use the spyglass", "go north", "go west",
    "ask Pim what he sells", "can I have a discount?", "go east", "take the biscuit", "go south", "go south",
    "drop the rope", "what am I carrying?", "go north", "drop the spyglass", "go north", "drop the biscuit", "go south",
    "go south", "take the glass lamp", "drop the glass lamp", "go up", "take the anchor",
    "go north", "take the spyglass", "go north", "take the biscuit", "go south",
    "drop the spyglass", "go north", "drop the biscuit", "go west", "tell Pim about the fog",
    "buy a ladder", "go east", "go south", "go south", "take the rope",
    "drop the rope", "look at the anchor", "take the tin lamp", "drop the tin lamp", "go north",
    "look around", "go south", "dance a jig", "take the rope", "go north",
    "drop the rope", "go south", "go north", "look at the cliffs", "take the rope",
    "go south", "look around", "what am I carrying?", "go north", "go south",
]


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def hardware() -> str:
    if os.getenv("HARDWARE"):
        return os.environ["HARDWARE"]
    ram = ""
    try:
        if os.name == "nt":
            import ctypes

            kb = ctypes.c_ulonglong()
            ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb))
            ram = f"{kb.value / 1048576:.0f} GB RAM"
        else:
            ram = f"{os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') / 1e9:.0f} GB RAM"
    except Exception:
        pass
    return ", ".join(x for x in (f"{platform.system()} {platform.release()}", platform.processor() or platform.machine(), f"{os.cpu_count()} threads", ram) if x)


def action_key(a: dict) -> tuple:
    """What must match for a turn's actions to count as correct. Free-text talk messages are ignored."""
    args, t, ok = a.get("args") or {}, a.get("type"), a.get("valid", True)
    if t in ("take", "drop"):
        detail = (args.get("item"),)
    elif t == "move":
        detail = (args.get("direction"),)
    elif t == "trade":
        detail = (args.get("item"), args.get("mode"))
    elif t == "use":
        detail = (args.get("item"), args.get("target") if ok else None)
    elif t == "look":
        detail = (args.get("target") if ok else None,)
    else:
        detail = ()
    return (t, ok, *detail)


def actions_match(expected: list[dict], got: list[dict]) -> bool:
    if len(expected) != len(got):
        return False
    for e, g in zip(expected, got):
        ek, gk = action_key(e), action_key(g)
        if not e.get("valid", True) and not (e.get("args") or {}):
            ek, gk = ek[:2], gk[:2]  # rejected action with unspecified argument: type + verdict
        if ek != gk:
            return False
    return True


def load_sessions(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class Client:
    def __init__(self, base: str, world):
        self.http = httpx.Client(base_url=base, timeout=90)
        self.world = world
        self.latencies: list[float] = []
        self.violations: list[dict] = []
        self.errors: list[dict] = []

    def new(self, name: str) -> tuple[str, dict]:
        sid = f"eval-{name}-{uuid.uuid4().hex[:8]}"
        r = self.http.post("/api/new", json={"session_id": sid})
        r.raise_for_status()
        return sid, r.json()["state"]

    def turn(self, sid: str, name: str, n: int, text: str, before: dict) -> tuple[dict | None, float]:
        t0 = time.perf_counter()
        try:
            r = self.http.post("/api/turn", json={"session_id": sid, "input": text})
            data = r.json()
            status = r.status_code
        except Exception as e:  # noqa: BLE001
            data, status = {"error": str(e)}, 0
        dt = time.perf_counter() - t0
        self.latencies.append(dt)
        if status != 200:
            self.errors.append({"session": name, "turn": n, "input": text, "status": status, "error": data.get("error")})
            return None, dt
        valid_types = [a["type"] for a in data["actions"] if a["valid"]]
        broken = check_public(self.world, data["state"], before, valid_types)
        if data["needs_clarification"] and data["state"] != before:
            broken.append("state changed on a clarification turn")
        if broken:
            self.violations.append({"session": name, "turn": n, "input": text, "violations": broken})
        return data, dt


def run_scripted(client: Client, sessions: list[dict], label: str) -> tuple[list[dict], Counter]:
    cases, kinds = [], Counter()
    for sess in sessions:
        name = sess.get("session") or sess.get("id")
        sid, state = client.new(name)
        for n, t in enumerate(sess.get("turns") or sess.get("steps"), 1):
            data, dt = client.turn(sid, name, n, t["input"], state)
            exp_actions = t.get("expected_actions", t.get("actions", []))
            exp_state = t.get("expected_state", t.get("state"))
            exp_clar = bool(t.get("needs_clarification"))
            if data is None:
                action_ok = state_ok = False
                got = {"error": True}
                failure = "http_error"
            else:
                state = data["state"]
                action_ok = actions_match(exp_actions, data["actions"]) and data["needs_clarification"] == exp_clar
                state_ok = exp_state is None or data["state"] == exp_state
                got = {"actions": data["actions"], "needs_clarification": data["needs_clarification"], "state": data["state"]}
                failure = None
                if not action_ok:
                    if data["needs_clarification"] and not exp_clar:
                        failure = "asked_unnecessarily"
                    elif exp_clar:
                        failure = "guessed_instead_of_asking"
                    elif not data["actions"]:
                        failure = "missed_command"
                    elif len(data["actions"]) != len(exp_actions):
                        failure = "wrong_action_count"
                    else:
                        failure = "wrong_action_or_argument"
                elif not state_ok:
                    failure = "state_drift_from_earlier_turn"
            if failure:
                kinds[failure] += 1
            cases.append({"set": label, "session": name, "turn": n, "input": t["input"],
                          "expected": {"actions": exp_actions, "needs_clarification": exp_clar, "state": exp_state},
                          "got": got, "action_ok": action_ok, "state_ok": state_ok, "failure_type": failure,
                          "latency_s": round(dt, 3), "pass": action_ok and state_ok})
    return cases, kinds


def summarise(cases: list[dict]) -> dict:
    n = len(cases) or 1
    return {"turns": len(cases), "action_accuracy": round(sum(c["action_ok"] for c in cases) / n, 3),
            "state_match": round(sum(c["state_ok"] for c in cases) / n, 3)}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_healthy(base: str, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            if httpx.get(f"{base}/api/health", timeout=2).json().get("ok"):
                return True
        except Exception:  # noqa: BLE001
            time.sleep(0.3)
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base-url", default=os.getenv("EVAL_BASE_URL"))
    ap.add_argument("--out", default=str(ROOT / "eval_results.json"))
    ap.add_argument("--skip-long", action="store_true", help="skip the 60-turn stability session")
    args = ap.parse_args()
    settings = get_settings()
    world = load_world(settings.world_path, settings.mechanics_path)

    server = None
    base = args.base_url or f"http://127.0.0.1:{settings.port}"
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    if not wait_healthy(base, 1.5):
        if args.base_url:
            print(f"No app at {base}")
            return 2
        port = free_port()
        base = f"http://127.0.0.1:{port}"
        env = {**os.environ, "DB_PATH": str(Path(tmp.name) / "eval.db"), "LOG_PATH": str(ROOT / "logs" / "eval_turns.jsonl")}
        print(f"Starting a temporary app on {base}")
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--port", str(port),
                                   "--log-level", "warning"], cwd=ROOT, env=env)
        if not wait_healthy(base, 40):
            server.kill()
            print("The app did not become healthy.")
            return 2
    try:
        client = Client(base, world)
        meta = client.http.get("/api/meta").json()
        model = "mock (rule-based parser and template narration, no LLM)" if meta.get("mock") else meta.get("model")
        print(f"Model: {model}")

        if not meta.get("mock"):  # fail early with a clear message if the model server is down
            sid, st = client.new("warmup")
            warm, _ = client.turn(sid, "warmup", 0, "walk north", st)
            if warm is None:
                print(f"Model unavailable: {client.errors[-1]['error']}\nStart your model server or run with MOCK_LLM=1.")
                return 2
            client.latencies.clear()
            client.violations.clear()

        print("Replaying sample sessions…")
        sample_cases, sample_kinds = run_scripted(client, load_sessions(EVAL / "sample_sessions.jsonl"), "samples")

        print("Replaying walkthrough…")
        sid, state = client.new("walkthrough")
        steps = [x.strip() for x in (EVAL / "walkthrough.txt").read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]
        trail = []
        for n, text in enumerate(steps, 1):
            data, _ = client.turn(sid, "walkthrough", n, text, state)
            if data is None:
                break
            state = data["state"]
            trail.append({"turn": n, "input": text, "actions": data["actions"], "room": state["room"], "status": state["status"]})
        won = state["status"] == "won"
        main_latencies = list(client.latencies)

        long_stats = {"turns": 0, "early_avg": 0.0, "late_avg": 0.0}
        if not args.skip_long:
            print("Running 60-turn stability session…")
            sid, state = client.new("long")
            times = []
            for n, text in enumerate(LONG_CYCLE[:60], 1):
                data, dt = client.turn(sid, "long", n, text, state)
                times.append(dt)
                if data:
                    state = data["state"]
            debug = client.http.get("/api/debug", params={"session_id": sid, "limit": 100}).json()["turns"]
            sizes = [t.get("parser", {}).get("prompt_chars", 0) for t in debug if t.get("parser", {}).get("prompt_chars")]
            long_stats = {"turns": len(times), "early_avg": round(statistics.mean(times[:10]), 3),
                          "late_avg": round(statistics.mean(times[-10:]), 3), "final_status": state["status"],
                          "parser_prompt_chars": {"first": sizes[0], "max": max(sizes), "last": sizes[-1]} if sizes else None}

        print("Replaying my adversarial cases…")
        extra_cases, extra_kinds = run_scripted(client, load_sessions(EVAL / "extra_sessions.jsonl"), "extra")

        s = summarise(sample_cases)
        results = {
            "model": model, "hardware": hardware(), "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "action_accuracy": s["action_accuracy"], "rule_violations": len(client.violations),
            "state_match": s["state_match"], "walkthrough_won": won,
            "latency_s": {"p50": round(pct(main_latencies, .5), 3), "p90": round(pct(main_latencies, .9), 3),
                          "early_avg": long_stats["early_avg"], "late_avg": long_stats["late_avg"]},
            "sample_turns": s["turns"], "long_session": long_stats,
            "extra_cases": summarise(extra_cases),
            "failure_types": {"samples": dict(sample_kinds), "extra": dict(extra_kinds)},
            "violations": client.violations, "http_errors": client.errors,
            "cases": sample_cases + extra_cases, "walkthrough": trail,
        }
        Path(args.out).write_text(json.dumps(results, indent=2), encoding="utf-8")

        print("\n=== RESULTS ===")
        for k in ("model", "hardware", "action_accuracy", "state_match", "rule_violations", "walkthrough_won", "latency_s", "extra_cases", "failure_types"):
            print(f"{k:18} {results[k]}")
        for c in results["cases"]:
            if not c["pass"]:
                got = [(a["type"], a["args"], a["reason"]) for a in c["got"].get("actions", [])]
                print(f"  FAIL {c['session']} #{c['turn']} {c['input']!r} [{c['failure_type']}] got={got}")
        print(f"\nWritten to {args.out}")
        return 0 if (won and not client.violations) else 1
    finally:
        if server:
            server.terminate()
            try:
                server.wait(10)
            except subprocess.TimeoutExpired:
                server.kill()
        tmp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
