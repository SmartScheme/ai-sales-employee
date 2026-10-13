import os
import subprocess

# Must run before any app import: settings and the engine are created at import time.
TEST_DB = "postgresql+asyncpg://app:app@localhost:5433/sales_ai_test"
os.environ["DATABASE_URL"] = TEST_DB
os.environ["VAPI_API_KEY"] = "test-vapi-key"
os.environ["VAPI_WEBHOOK_SECRET"] = "test-webhook-secret"
os.environ["TELEGRAM_BOT_TOKEN"] = ""
os.environ["ADMIN_API_KEY"] = "test-admin-key"

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.database import SessionFactory  # noqa: E402
from app.main import app  # noqa: E402
from tests.helpers import FakeVapi  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def migrated_db():
    subprocess.run(
        ["alembic", "upgrade", "head"], check=True, env={**os.environ, "DATABASE_URL": TEST_DB}
    )


@pytest.fixture(autouse=True)
async def clean_db():
    async with SessionFactory() as s:
        await s.execute(text("TRUNCATE tenants, outbox_events CASCADE"))
        await s.commit()


@pytest.fixture
async def client():
    fake = FakeVapi()
    app.state.vapi = fake
    app.state.http = httpx.AsyncClient(timeout=5)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        c.fake_vapi = fake
        yield c
