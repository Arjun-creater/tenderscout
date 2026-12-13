"""Create a login for an existing company, e.g. the demo company from `make seed`.

    make create-user email=you@firm.in [name="Your Name"] [company=<uuid>]

The password is asked for in the terminal (twice, not echoed): it never goes
into shell history, code or .env. Without `company`, the first company (the
demo company) is used. New companies sign up in the web app instead.
"""

import argparse
import asyncio
import getpass
import sys
import uuid

from sqlalchemy import select

from apps.api.accounts import PASSWORD_RULE, AuthError, add_user, password_problem
from db.models import Company
from db.session import get_sessionmaker


def ask_password() -> str:
    while True:
        first = getpass.getpass(f"Password ({PASSWORD_RULE.lower()}): ")
        if problem := password_problem(first):
            print(problem)
            continue
        if getpass.getpass("Again: ") == first:
            return first
        print("They don't match. Try again.")


async def main(email: str, name: str, company_id: uuid.UUID | None) -> int:
    async with get_sessionmaker()() as s:
        stmt = select(Company)
        stmt = (
            stmt.where(Company.id == company_id)
            if company_id
            else stmt.order_by(Company.created_at).limit(1)
        )
        company = await s.scalar(stmt)
        if company is None:
            print(
                "No such company. Run `make seed` first, or pass company=<uuid>.", file=sys.stderr
            )
            return 1
        password = ask_password()
        try:
            user = await add_user(
                s, email=email, password=password, full_name=name, company=company
            )
        except AuthError as exc:
            print(exc, file=sys.stderr)
            return 1
        await s.commit()
    print(f"Created {user.email} for {company.name}. Log in at /login.")
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--email", required=True)
    p.add_argument("--name", default="")
    p.add_argument("--company", type=uuid.UUID)
    a = p.parse_args()
    sys.exit(asyncio.run(main(a.email, a.name or a.email.split("@")[0], a.company)))
