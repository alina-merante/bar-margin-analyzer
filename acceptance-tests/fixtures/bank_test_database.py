from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def get_bank_test_engine():
    processes = []

    for p in Path("/proc").glob("[0-9]*"):
        try:
            args = (p / "cmdline").read_bytes().split(b"\0")

            if b"app.main:app" in args and b"8002" in args:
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

    assert url.database == "bank_ui_test"
    assert url.host in ("localhost", "127.0.0.1")
    assert url.port == 55439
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

        assert revision == "20261216_0020"

        readonly = conn.execute(
            text("SHOW transaction_read_only")
        ).scalar_one()

        assert readonly == "on"

    return engine
