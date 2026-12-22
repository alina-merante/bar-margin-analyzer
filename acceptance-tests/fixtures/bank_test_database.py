import os
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def get_bank_test_engine():
    profiles = {
        "bank": (8002, 55439, "bank_ui_test", "20261216_0020"),
        "integration": (8003, 55440, "integration_ui_test", "20261217_0021"),
    }
    profile = os.environ.get("BMA_TEST_PROFILE", "bank")
    assert profile in profiles, "Profilo acceptance non consentito"

    backend_port, database_port, database_name, expected_revision = profiles[profile]
    processes = []

    for p in Path("/proc").glob("[0-9]*"):
        try:
            args = (p / "cmdline").read_bytes().split(b"\0")

            if b"app.main:app" in args and str(backend_port).encode() in args:
                processes.append(p)

        except OSError:
            pass

    assert len(processes) == 1, (
        "Backend bancario isolato non univoco o non attivo"
    )

    env = dict(
        item.split(b"=", 1)
        for item in (
            processes[0] / "environ"
        ).read_bytes().split(b"\0")
        if b"=" in item
    )

    url = make_url(env[b"DATABASE_URL"].decode())

    assert url.database == database_name
    assert url.host in ("localhost", "127.0.0.1")
    assert url.port == database_port
    assert url.get_backend_name() == "postgresql"
    assert not url.query

    engine = create_engine(
        url,
        connect_args={
            "options": "-c default_transaction_read_only=on"
        },
    )

    with engine.connect() as conn:
        revision = conn.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()

        assert revision == expected_revision

        readonly = conn.execute(
            text("SHOW transaction_read_only")
        ).scalar_one()

        assert readonly == "on"

    return engine
