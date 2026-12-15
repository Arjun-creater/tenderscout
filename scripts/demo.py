"""Demo mode: show its state, and pin the finished examples every visitor sees.

    python -m scripts.demo status               the demo account and its analyses
    python -m scripts.demo pin                  pin every finished analysis it has now
    python -m scripts.demo pin <analysis-id>... pin these
    python -m scripts.demo unpin <analysis-id>...

(On the live site: make live-demo, make live-demo-pin.)

Pinned analyses aren't removed by the hourly demo cleanup, and demo visitors
can't change them (no decision, no questions). So: run one or two analyses as
the demo account, take them as far as you want shown (a bid decision makes
the checklist and drafts), then pin them.
"""

import argparse
import asyncio
import sys
import uuid

from sqlalchemy import select, update

from apps.api.accounts import normalize_email
from core.config import get_settings
from db.models import Analysis, Tender, User
from db.models.enums import AnalysisStatus
from db.session import get_sessionmaker

FINISHED = (AnalysisStatus.AWAITING_DECISION, AnalysisStatus.COMPLETED)


async def main(command: str, ids: list[uuid.UUID]) -> int:
    demo = get_settings().demo_email
    if not demo:
        print("Demo mode is off: set DEMO_EMAIL to the demo account's email.", file=sys.stderr)
        return 1
    async with get_sessionmaker()() as s:
        company_id = await s.scalar(
            select(User.company_id).where(User.email == normalize_email(demo))
        )
        if company_id is None:
            print(f"No account {demo}: create it first (make live-user).", file=sys.stderr)
            return 1
        mine = Analysis.company_id == company_id
        if command in ("pin", "unpin"):
            stmt = update(Analysis).where(mine).values(pinned=command == "pin")
            if ids:
                stmt = stmt.where(Analysis.id.in_(ids))
            elif command == "pin":
                stmt = stmt.where(Analysis.status.in_(FINISHED))
            else:
                print("unpin needs the analysis ids.", file=sys.stderr)
                return 1
            changed = len((await s.execute(stmt.returning(Analysis.id))).all())
            await s.commit()
            print(f"{command}ned {changed} analyses.")
        rows = await s.execute(
            select(Analysis.id, Analysis.status, Analysis.pinned, Analysis.created_at, Tender.title)
            .join(Tender, Tender.id == Analysis.tender_id)
            .where(mine)
            .order_by(Analysis.created_at)
        )
        print(f"Demo account {demo}:")
        for a_id, status, pinned, created, title in rows:
            mark = "PINNED" if pinned else "      "
            print(f"  {mark} {a_id}  {status.value:<18} {created:%d %b %H:%M}  {title[:50]}")
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("command", choices=["status", "pin", "unpin"])
    p.add_argument("ids", nargs="*", type=uuid.UUID)
    a = p.parse_args()
    sys.exit(asyncio.run(main(a.command, a.ids)))
