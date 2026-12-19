"""Web server: serves the page and a WebSocket the page talks through. Listens on localhost only."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from .agent import ChatSession
from .config import LOG_FILE, OLLAMA_HOST, Config
from .tools import TOOL_GROUPS, TOOLS

STATIC = Path(__file__).resolve().parent / "static"
app = FastAPI()
cfg = Config()


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


async def list_models() -> dict:
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(f"{OLLAMA_HOST}/api/tags")
            r.raise_for_status()
        return {"ok": True, "models": sorted(m["name"] for m in r.json().get("models", []))}
    except Exception as e:
        return {"ok": False, "models": [], "error": f"Can't reach Ollama at {OLLAMA_HOST}: {e}"}


def _origin_ok(ws: WebSocket) -> bool:
    """Stop other websites open in your browser from connecting to this page's socket."""
    origin = ws.headers.get("origin")
    if not origin:
        return True
    return urlparse(origin).hostname in ("localhost", "127.0.0.1", "::1")


def _recent_log(n: int = 50) -> list[dict]:
    import json
    if not LOG_FILE.exists():
        return []
    lines = LOG_FILE.read_text(encoding="utf-8").splitlines()[-n:]
    return [json.loads(line) for line in lines if line.strip()]


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    if not _origin_ok(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    lock = asyncio.Lock()

    async def send(msg: dict) -> None:
        async with lock:
            try:
                await ws.send_json(msg)
            except Exception:
                pass

    session = ChatSession(cfg, send)

    async def send_state() -> None:
        groups = {g: {"label": label, "tools": [t.name for t in TOOLS.values() if t.group == g]}
                  for g, label in TOOL_GROUPS.items()}
        await send({"type": "config", **cfg.as_dict(), "groups": groups, "host": OLLAMA_HOST})

    async def send_models() -> None:
        m = await list_models()
        if m["ok"] and m["models"] and cfg.model not in m["models"]:
            cfg.model = m["models"][0]
            cfg.save()
            await send_state()
        await send({"type": "models", **m, "current": cfg.model})

    await send_state()
    await send({"type": "log_history", "entries": _recent_log()})
    await send_models()

    try:
        while True:
            msg = await ws.receive_json()
            kind = msg.get("type")
            if kind == "chat":
                text = str(msg.get("text", "")).strip()
                if text:
                    session.start(text)
            elif kind == "permission_reply":
                session.answer_permission(msg.get("id", ""), msg.get("decision", "deny"),
                                          str(msg.get("reason", "")))
            elif kind == "add_folder":
                try:
                    cfg.add_folder(str(msg.get("path", "")))
                except ValueError as e:
                    await send({"type": "error", "message": str(e)})
                await send_state()
            elif kind == "remove_folder":
                cfg.remove_folder(str(msg.get("path", "")))
                await send_state()
            elif kind == "set_tool":
                g = msg.get("group")
                if g in cfg.enabled:
                    cfg.enabled[g] = bool(msg.get("enabled"))
                    cfg.save()
                await send_state()
            elif kind == "set_model":
                cfg.model = str(msg.get("model", ""))
                cfg.save()
                await send_state()
            elif kind == "refresh_models":
                await send_models()
            elif kind == "pause":
                session.stop()
            elif kind == "new_chat":
                session.new_chat()
                await send({"type": "cleared"})
    except WebSocketDisconnect:
        session.stop()


def main() -> None:
    import uvicorn
    port = int(os.environ.get("XCUTION_PORT", "8765"))
    print(f"\n  Xcution is running: open http://127.0.0.1:{port}\n")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
