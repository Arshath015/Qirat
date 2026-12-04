"""What a public demo needs on top of the local app: sample data on startup, a message limit and the built frontend."""
from __future__ import annotations

import os
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.db.base import Base
from app.db.models import MediaFile


def database_url(configured: str, environ=os.environ) -> str:
    """A hosted Postgres (DATABASE_URL, as database providers set it) wins over the local SQLite file."""
    url = environ.get("DATABASE_URL", "")
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return configured


def create_tables(engine) -> None:
    """Several instances can start at once on an empty database: the one that loses the race tries again."""
    for attempt in range(3):
        try:
            Base.metadata.create_all(engine)
            return
        except SQLAlchemyError:
            if attempt == 2:
                raise
            time.sleep(1)


def seed_demo(app: FastAPI) -> None:
    from app.seed import seed
    try:
        with app.state.sessions.begin() as session:
            seed(session, app.state.clock())
    except IntegrityError:
        pass  # another instance filled the shared database first


class SharedMedia:
    """Photos and PDFs are written to local disk. With a shared database and several instances, each file is also kept
    in the database, and an instance that does not have it yet writes it back to disk before handling a request."""

    def __init__(self, sessions, folder: Path):
        self.sessions, self.folder = sessions, Path(folder)
        self.known: set[str] = set()  # names already both on this disk and in the database

    def pull(self) -> None:
        with self.sessions() as session:
            for name in session.scalars(select(MediaFile.name)).all():
                if name in self.known:
                    continue
                target = self.folder / name
                if not target.is_file():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(session.get(MediaFile, name).data)
                self.known.add(name)

    def push(self) -> None:
        if not self.folder.is_dir():
            return
        for path in self.folder.rglob("*"):
            name = path.relative_to(self.folder).as_posix()
            if name in self.known or not path.is_file():
                continue
            try:
                with self.sessions.begin() as session:
                    session.merge(MediaFile(name=name, data=path.read_bytes()))
                self.known.add(name)
            except IntegrityError:
                pass


def share_media(app: FastAPI) -> None:
    media = SharedMedia(app.state.sessions, app.state.media_dir)

    @app.middleware("http")
    async def sync(request: Request, call_next):
        if not request.url.path.startswith("/api/") or request.url.path == "/api/health":
            return await call_next(request)
        await run_in_threadpool(media.pull)
        response = await call_next(request)
        await run_in_threadpool(media.push)
        return response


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
