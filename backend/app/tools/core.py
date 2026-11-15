"""Tool plumbing: the context every tool receives, id generation, and the registry the planner uses."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.llm.base import LLMProvider


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC everywhere


@dataclass
class ToolContext:
    session: Session
    settings: Settings
    llm: LLMProvider | None = None
    now: Callable[[], datetime] = utcnow
    media_dir: Path = field(default_factory=lambda: Path("./var/media"))
    # Step 6 plugs in the quote-PDF renderer: (ctx, quote_row, quote, lang) -> (path, text embedded in the PDF)
    pdf_renderer: Callable | None = None

    def __post_init__(self):
        self.media_dir = Path(self.media_dir)


def next_id(session: Session, model, prefix: str, now: datetime) -> str:
    n = session.scalar(select(func.count()).select_from(model)) + 1
    return f"{prefix}-{now.year}-{n:04d}"


class Tool(BaseModel):
    model_config = {"arbitrary_types_allowed": True}
    name: str
    description: str
    input_model: type[BaseModel]
    fn: Callable


REGISTRY: dict[str, Tool] = {}


def tool(name: str, description: str, input_model: type[BaseModel]):
    def deco(fn):
        REGISTRY[name] = Tool(name=name, description=description, input_model=input_model, fn=fn)
        return fn
    return deco


def call_tool(name: str, ctx: ToolContext, args: dict) -> BaseModel:
    """Validate ``args`` against the tool's input model and run it."""
    t = REGISTRY[name]
    return t.fn(ctx, t.input_model.model_validate(args))
