"""Create a dashboard user for a tenant. Prints a generated password once if none is given.

uv run python scripts/create_user.py --slug premium-estate --email owner@agency.uz --role owner
"""

import argparse
import asyncio
import secrets

from sqlalchemy import select

import app.core.models  # noqa: F401
from app.core.database import SessionFactory, engine
from app.modules.identity.application.service import create_user
from app.modules.tenant.infrastructure.models import TenantModel


async def run(args: argparse.Namespace) -> None:
    password = args.password or secrets.token_urlsafe(12) + "7!"
    try:
        async with SessionFactory() as s, s.begin():
            tenant = await s.scalar(select(TenantModel).where(TenantModel.slug == args.slug))
            if tenant is None:
                raise SystemExit(f"Tenant {args.slug!r} not found")
            user = await create_user(s, tenant.id, args.email, password, args.name, args.role)
        print(f"email={user.email}")
        if not args.password:
            print(f"password={password}   <- shown once")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--slug", required=True)
    p.add_argument("--email", required=True)
    p.add_argument("--name")
    p.add_argument("--role", choices=["owner", "manager"], default="manager")
    p.add_argument("--password")
    asyncio.run(run(p.parse_args()))
