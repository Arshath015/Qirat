"""One maintenance pass: re-price watched quotes, mark due reminders, purge expired personal data.

Run from the API (POST /api/jeweller/maintenance/run), the optional background loop
(QIRAT_MAINTENANCE_INTERVAL_SECONDS), or cron: ``python -m app.maintenance``.
"""
from __future__ import annotations

from app.privacy.retention import purge_expired
from app.tools.core import ToolContext
from app.watcher.reprice import check_rate_watches, process_reminders


def run_maintenance(ctx: ToolContext) -> dict:
    return {"repriced": check_rate_watches(ctx), "reminders_due": process_reminders(ctx), "purged": purge_expired(ctx)}


if __name__ == "__main__":
    from app.config import get_settings
    from app.db import models  # noqa: F401
    from app.db.base import Base, make_engine, make_session_factory
    from app.tools.core import utcnow

    s = get_settings()
    engine = make_engine(s.database_url)
    Base.metadata.create_all(engine)
    with make_session_factory(engine).begin() as session:
        print(run_maintenance(ToolContext(session=session, settings=s, media_dir=s.media_dir)))
