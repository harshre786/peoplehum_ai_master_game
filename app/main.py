"""HTTP API (brief section 8) and static UI. /api/health, /api/new and /api/turn match the contract exactly;
the other endpoints exist only for the UI (save/load, side-panel view, debug)."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from .config import ROOT, Settings, get_settings
from .game import Game, UnknownSession
from .llm import LLMClient, LLMUnavailable
from .state import Store
from .turnlog import TurnLog
from .world import load_world

log = logging.getLogger("game")
STATIC = ROOT / "static"
SLOT_RE = re.compile(r"^[\w \-.]{1,40}$")


class BadRequest(ValueError):
    pass


async def body_of(request: Request, *fields: str) -> dict:
    try:
        data = json.loads(await request.body() or b"")
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise BadRequest("malformed JSON")
    if not isinstance(data, dict):
        raise BadRequest("body must be a JSON object")
    for f in fields:
        if not isinstance(data.get(f), str):
            raise BadRequest(f"missing or non-string field: {f}")
    if "session_id" in fields and not (0 < len(data["session_id"]) <= 200):
        raise BadRequest("session_id must be 1-200 characters")
    return data


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    world = load_world(settings.world_path, settings.mechanics_path)
    llm = None if settings.mock_llm else LLMClient(settings)
    game = Game(world, Store(Path(settings.db_path)), TurnLog(Path(settings.log_path)), settings, llm)

    async def warm_up() -> None:
        """Ask the model server to load the model now, so the first real turn isn't slow. Best effort."""
        try:
            await llm.chat([{"role": "user", "content": 'Reply with {"ok": true}'}], max_tokens=8, json_mode=True)
        except LLMUnavailable as e:
            log.warning("model warm-up failed (%s); check LLM_BASE_URL / LLM_MODEL", e)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task = asyncio.create_task(warm_up()) if llm else None
        yield
        if llm:
            task.cancel()
            await llm.aclose()

    app = FastAPI(title="AI Game Master", lifespan=lifespan)
    app.state.game = game

    def err(status: int, message: str) -> JSONResponse:
        return JSONResponse({"error": message}, status_code=status)

    @app.exception_handler(BadRequest)
    async def _bad(_: Request, e: BadRequest):
        return err(400, str(e))

    @app.exception_handler(UnknownSession)
    async def _unknown(_: Request, e: UnknownSession):
        return err(404, "unknown session_id")

    @app.exception_handler(LLMUnavailable)
    async def _llm(_: Request, e: LLMUnavailable):
        log.warning("model unavailable: %s", e)
        return err(503, "The storyteller is unavailable right now. Nothing has changed; try again.")

    @app.exception_handler(HTTPException)
    async def _http(_: Request, e: HTTPException):
        return err(e.status_code, str(e.detail))

    @app.middleware("http")
    async def _safety_net(request: Request, call_next):
        try:
            response = await call_next(request)
        except Exception:  # never leak a stack trace to the player
            log.exception("unhandled error")
            return err(500, "Something went wrong. Nothing has changed; try again.")
        if not request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    # ------------------------------------------------------------- contract endpoints
    @app.get("/api/health")
    async def health():
        return {"ok": True}

    @app.post("/api/new")
    async def new(request: Request):
        data = await body_of(request, "session_id")
        state = await game.new_game(data["session_id"])
        return {"state": state.public()}

    @app.post("/api/turn")
    async def turn(request: Request):
        data = await body_of(request, "session_id", "input")
        return await game.turn(data["session_id"], data["input"])

    # ------------------------------------------------------------- UI endpoints
    @app.get("/api/meta")
    async def meta():
        return {"title": world.title, "intro": world.intro, "mock": settings.mock_llm,
                "model": "mock" if settings.mock_llm else settings.llm_model,
                "inventory_limit": world.mechanics.inventory_limit, "health_max": world.mechanics.health_max,
                "examples": example_commands()}

    def example_commands() -> list[str]:
        start = world.rooms[world.start["room"]]
        portable = [world.item_name(i) for i in start.items if world.items[i].portable]
        out = ["look around"]
        if portable:
            out.append(f"take the {portable[0]} and go {next(iter(start.exits))}")
        out.append("what am I carrying?")
        return out

    @app.get("/api/view")
    async def view(session_id: str):
        state, transcript = game.get(session_id)
        return {"state": state.public(), "view": game.engine.view(state), "transcript": transcript, "turn": state.turn}

    @app.get("/api/debug")
    async def debug(session_id: str, limit: int = 30):
        game.get(session_id)
        return {"turns": game.log.recent(session_id, max(1, min(limit, 100)))}

    @app.get("/api/saves")
    async def saves(session_id: str):
        return {"saves": game.store.list_slots(session_id)}

    def _slot(data: dict) -> str:
        if not SLOT_RE.match(data["slot"].strip()):
            raise BadRequest("slot names are 1-40 letters, numbers, spaces, dots or dashes")
        return data["slot"].strip()

    @app.post("/api/save")
    async def save(request: Request):
        data = await body_of(request, "session_id", "slot")
        slot = _slot(data)
        if not game.store.save_slot(data["session_id"], slot):
            raise UnknownSession(data["session_id"])
        return {"ok": True, "slot": slot}

    @app.post("/api/load")
    async def load(request: Request):
        data = await body_of(request, "session_id", "slot")
        if not game.store.load_slot(data["session_id"], _slot(data)):
            return err(404, "no such save")
        game.log.clear(data["session_id"])
        state, _ = game.get(data["session_id"])
        return {"state": state.public()}

    @app.post("/api/delete_save")
    async def delete_save(request: Request):
        data = await body_of(request, "session_id", "slot")
        game.store.delete_slot(data["session_id"], _slot(data))
        return {"ok": True}

    # ------------------------------------------------------------- UI
    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
