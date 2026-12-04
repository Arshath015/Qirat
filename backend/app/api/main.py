from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Callable

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings
from app.db import models  # noqa: F401
from app.db.base import make_engine, make_session_factory
from app.llm.factory import get_llm
from app.tools.core import utcnow

from . import catalog, customer, hosting, jeweller, orders, sizing, stock, test_recording


async def _maintenance_loop(app: FastAPI, interval: int) -> None:
    from app.maintenance import run_maintenance
    from app.tools.core import ToolContext

    def once():
        st = app.state
        with st.sessions.begin() as session:
            run_maintenance(ToolContext(session=session, settings=st.settings, llm=st.llm, now=st.clock,
                                        media_dir=st.media_dir, pdf_renderer=st.pdf_renderer))

    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(once)
        except Exception:  # a failed pass must not kill the loop; it is retried next interval
            pass


def create_app(settings: Settings | None = None, *, clock: Callable = utcnow, llm=None) -> FastAPI:
    settings = settings or get_settings()
    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        task = None
        if settings.maintenance_interval_seconds > 0:
            task = asyncio.create_task(_maintenance_loop(app, settings.maintenance_interval_seconds))
        yield
        if task:
            task.cancel()

    app = FastAPI(title="Qirat custom-order agent", version="0.1.0", lifespan=lifespan)
    url = hosting.database_url(settings.database_url) if settings.demo_seed else settings.database_url
    engine = make_engine(url)
    hosting.create_tables(engine)
    st = app.state
    st.settings, st.engine, st.sessions, st.clock = settings, engine, make_session_factory(engine), clock
    st.llm = llm if llm is not None else get_llm(settings)
    st.media_dir = Path(settings.media_dir)
    st.pdf_renderer = None
    if settings.demo_seed:
        hosting.seed_demo(app)
        if not url.startswith("sqlite"):
            hosting.share_media(app)
    if settings.rate_limit_per_minute > 0:
        hosting.limit_messages(app, settings.rate_limit_per_minute)
    try:  # step 6 provides the PDF renderer; absent PDF support must not stop the API
        from app.docs.quote_pdf import render_quote_pdf
        st.pdf_renderer = render_quote_pdf
    except ImportError:
        pass
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                       allow_methods=["*"], allow_headers=["*"])
    app.include_router(customer.router, prefix="/api")
    app.include_router(test_recording.router, prefix="/api")
    app.include_router(catalog.router, prefix="/api")
    app.include_router(sizing.router, prefix="/api")
    app.include_router(jeweller.router, prefix="/api/jeweller")
    app.include_router(stock.router, prefix="/api/jeweller")
    app.include_router(orders.router, prefix="/api/jeweller")

    @app.get("/api/health")
    def health():
        return {"status": "ok", "llm_provider": st.llm.name, "preview_provider": settings.preview_provider}

    if settings.static_dir:
        hosting.serve_frontend(app, settings.static_dir)

    return app
