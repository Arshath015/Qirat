"""What a public demo needs on top of the local app: sample data on startup, a message limit and the built frontend."""
from __future__ import annotations

import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse


def seed_demo(app: FastAPI) -> None:
    from app.seed import seed
    with app.state.sessions.begin() as session:
        seed(session, app.state.clock())


def limit_messages(app: FastAPI, per_minute: int) -> None:
    """Per client address, in this process only: it protects the model keys from one runaway client, nothing more."""
    seen: dict[str, deque] = defaultdict(deque)

    @app.middleware("http")
    async def limit(request: Request, call_next):
        path = request.url.path
        if request.method == "POST" and (path == "/api/cases" or path.endswith("/reply")):
            forwarded = request.headers.get("x-forwarded-for", "")
            who = forwarded.split(",")[0].strip() or (request.client.host if request.client else "")
            now, hits = time.monotonic(), seen[who]
            while hits and now - hits[0] > 60:
                hits.popleft()
            if len(hits) >= per_minute:
                return JSONResponse({"detail": "Too many messages. Please wait a minute."}, status_code=429)
            hits.append(now)
        return await call_next(request)


def serve_frontend(app: FastAPI, folder: str) -> None:
    """Register after every API router: any other GET is a file of the build, or the single page app."""
    root = Path(folder).resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str):
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not found")
        target = (root / path).resolve()
        if path and target.is_relative_to(root) and target.is_file():
            return FileResponse(target)
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
