"""Request plumbing: one DB session per request (commit on success), jeweller auth, tool context."""
from __future__ import annotations

import secrets
from typing import Iterator

from fastapi import Depends, Header, HTTPException, Request

from app.tools.core import ToolContext, utcnow


def get_ctx(request: Request) -> Iterator[ToolContext]:
    st = request.app.state
    session = st.sessions()
    ctx = ToolContext(session=session, settings=st.settings, llm=st.llm, now=st.clock,
                      media_dir=st.media_dir, pdf_renderer=st.pdf_renderer)
    try:
        yield ctx
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


class Jeweller:
    def __init__(self, name: str):
        self.name = name


def require_jeweller(request: Request, authorization: str | None = Header(default=None),
                     x_jeweller_name: str | None = Header(default=None)) -> Jeweller:
    """Shared-secret bearer token. A placeholder for real staff authentication."""
    token = (authorization or "").removeprefix("Bearer ").strip()
    if not token or not secrets.compare_digest(token, request.app.state.settings.jeweller_token):
        raise HTTPException(status_code=401, detail="Jeweller authentication required.")
    return Jeweller((x_jeweller_name or "jeweller")[:64])


CtxDep = Depends(get_ctx)
JewellerDep = Depends(require_jeweller)
