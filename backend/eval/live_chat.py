"""Play a conversation against the REAL LLM (keys from backend/.env) in a throwaway database, and print what the customer sees.

    python -m eval.live_chat                       # the demo scenario with samples/ring_rose_gold_3_stones.png
    python -m eval.live_chat "your first message" "your reply" "another reply"

Each message is also checked: any number a customer sees must be one that code produced (the number check), and the
report says whether the wording came from the model or from the template fallback.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from app.config import Settings
from app.db import models  # noqa: F401
from app.db.base import Base, make_engine, make_session_factory
from app.db.models import AuditLog, Outbox
from app.llm.factory import get_llm
from app.planner.loop import customer_reply, start_case
from app.seed import seed
from app.tools.core import ToolContext, utcnow

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "ring_rose_gold_3_stones.png"
DEMO = ["I want something like this, but can you make the centre stone a bit smaller? Budget around AED 5,000",
        "18K, ring size 12", "yes"]


def main(messages: list[str]) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="qirat-live-"))
    settings = Settings(database_url=f"sqlite:///{tmp / 'live.db'}", media_dir=str(tmp / "media"))
    if settings.llm_provider != "groq" or not settings.groq_keys:
        sys.exit("No Groq keys configured: set GROQ_API_KEY_1.. in backend/.env and QIRAT_LLM_PROVIDER=groq")
    llm = get_llm(settings)
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as session:
        seed(session, utcnow())
        ctx = ToolContext(session=session, settings=settings, llm=llm, media_dir=tmp / "media")
        shown = 0

        def show(label: str, st) -> None:
            nonlocal shown
            rows = session.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id).all()
            for r in rows[shown:]:
                print(f"  agent [{r.kind}]: {r.body}")
            shown = len(rows)
            sp = st.spec
            print(f"  -> understood: piece={sp.piece_type.value} karat={sp.karat.value} colour={sp.colour.value} "
                  f"budget={sp.budget_aed.value} centre_stone_change={sp.centre_stone_change.value} "
                  f"stones={[(s.type, str(s.carat_each)) for s in (sp.stones.value or [])]}")
            print(f"  -> waiting: {st.waiting}  pending: {st.pending_fields}  suggestion: {st.suggestion}\n")

        print(f"customer: {messages[0]}   [+ photo {SAMPLE.name}]")
        st = start_case(ctx, messages[0], image_path=str(SAMPLE))
        show("start", st)
        for m in messages[1:]:
            if st.waiting != "customer":
                break
            print(f"customer: {m}")
            st = customer_reply(ctx, st.case_id, m)
            show("reply", st)
        rows = session.query(AuditLog).filter_by(case_id=st.case_id).order_by(AuditLog.step_no).all()
        print("trace:", " > ".join(f"{r.tool}({r.decided_by})" for r in rows))
        by = [(r.tool, (r.output_json or {}).get("composed_by"), (r.output_json or {}).get("composed_note")) for r in rows
              if r.output_json and (r.output_json or {}).get("composed_by")]
        print("wording written by:", by)
        print("key pool:", getattr(llm, "pool", None) and llm.pool.status())


if __name__ == "__main__":
    main(sys.argv[1:] or DEMO)
