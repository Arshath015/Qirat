from __future__ import annotations

from pathlib import Path
from typing import Callable

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings
from app.db import models  # noqa: F401
from app.db.base import Base, make_engine, make_session_factory
from app.llm.factory import get_llm
from app.tools.core import utcnow

from . import customer, jeweller


def create_app(settings: Settings | None = None, *, clock: Callable = utcnow, llm=None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Qirat custom-order agent", version="0.1.0")
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    st = app.state
    st.settings, st.engine, st.sessions, st.clock = settings, engine, make_session_factory(engine), clock
    st.llm = llm if llm is not None else get_llm(settings)
    st.media_dir = Path(settings.media_dir)
    st.pdf_renderer = None
    try:  # step 6 provides the PDF renderer; absent PDF support must not stop the API
        from app.docs.quote_pdf import render_quote_pdf
        st.pdf_renderer = render_quote_pdf
    except ImportError:
        pass
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                       allow_methods=["*"], allow_headers=["*"])
    app.include_router(customer.router, prefix="/api")
    app.include_router(jeweller.router, prefix="/api/jeweller")

    @app.get("/api/health")
    def health():
        return {"status": "ok", "llm_provider": st.llm.name, "preview_provider": settings.preview_provider}

    return app
