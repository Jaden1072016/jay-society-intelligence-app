import os

os.environ.setdefault("DATABASE_URL", "postgresql://jsi@/jsi_test?host=/var/tmp/jsipg&port=55432")
os.environ["TOKEN_ENC_KEY"] = "test-token-enc-key-0123456789abcdef-XYZ"
os.environ["AUTH_SECRET"] = "test-auth-secret-0123456789abcdef-XYZ"
os.environ["OWNER_PASSWORD"] = "correct horse battery staple"
os.environ["VIDIQ_API_KEY"] = "vq_test_key_ABCDEFGHIJKLMNOP1234"
os.environ["PUBLIC_BASE_URL"] = "https://jsi.example.test"
os.environ.pop("STATIC_DIR", None)
import tempfile  # noqa: E402
os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="jsi-media-")
os.environ.pop("ANTHROPIC_API_KEY", None)

import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from jsi.db import engine  # noqa: E402
from jsi.models import Base  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def schema():
    eng = engine()
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield
    eng.dispose()


@pytest.fixture(autouse=True)
def clean():
    yield
    eng = engine()
    names = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))
    with eng.begin() as c:
        c.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    from jsi.providers import mcp_client
    mcp_client.BREAKER.__init__()
