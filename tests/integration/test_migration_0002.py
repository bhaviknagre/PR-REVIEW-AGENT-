"""0002_jobs_kind on real Postgres 16: columns, backfill, dedupe uniqueness, downgrade-safety."""

import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.docker
ROOT = Path(__file__).resolve().parents[2]
NEW_COLS = {"kind", "payload", "dedupe_key", "run_after"}


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=120)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    if shutil.which("docker") is None or _docker("info").returncode != 0:
        pytest.skip("Docker unavailable")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    name = f"pr-review-mig-{uuid.uuid4().hex[:8]}"
    run = _docker(
        "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=pw",
        "-p", f"127.0.0.1:{port}:5432", "postgres:16-alpine",
    )  # fmt: skip
    if run.returncode != 0:
        pytest.skip(f"cannot start postgres container: {run.stderr.strip()}")
    try:
        eng = create_engine(f"postgresql+psycopg://postgres:pw@127.0.0.1:{port}/postgres")
        for _ in range(60):
            try:
                eng.connect().close()
                break
            except Exception:
                time.sleep(1)
        else:
            pytest.fail("postgres did not become ready")
        yield eng
        eng.dispose()
    finally:
        _docker("rm", "-fv", name)


def _migrate(engine: Engine, action: str, rev: str) -> None:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "src/pr_review/store/migrations"))
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        getattr(command, action)(cfg, rev)
        conn.commit()


def _cols(engine: Engine) -> dict[str, dict]:
    return {c["name"]: c for c in inspect(engine).get_columns("jobs")}


def _insert(engine: Engine, pr: int, extra: str = "", vals: str = "") -> None:
    with engine.begin() as c:
        c.execute(
            text(
                f"INSERT INTO jobs (id, repo, pr_number, head_sha, installation_id, status{extra}) "
                f"VALUES (gen_random_uuid(), 'o/r', {pr}, 's{pr}', 7, 'queued'{vals})"
            )
        )


def test_0002_upgrade_downgrade(engine: Engine) -> None:
    _migrate(engine, "upgrade", "0001")
    assert not NEW_COLS & _cols(engine).keys()
    _insert(engine, 1)  # pre-existing 0001 row

    _migrate(engine, "upgrade", "head")
    cols = _cols(engine)
    assert NEW_COLS <= cols.keys()
    assert cols["kind"]["nullable"] is False and cols["kind"]["type"].length == 32
    assert cols["payload"]["nullable"] is False
    assert cols["payload"]["type"].__class__.__name__ == "JSONB"
    assert cols["dedupe_key"]["nullable"] is True and cols["dedupe_key"]["type"].length == 255
    assert cols["run_after"]["nullable"] is True and cols["run_after"]["type"].timezone is True
    uniques = [u["column_names"] for u in inspect(engine).get_unique_constraints("jobs")]
    assert ["dedupe_key"] in uniques
    assert ["repo", "pr_number", "head_sha"] in uniques

    with engine.connect() as c:
        row = c.execute(text("SELECT kind, payload, dedupe_key FROM jobs WHERE pr_number=1")).one()
    assert tuple(row) == ("review", {}, None)

    _insert(engine, 2)  # multiple NULL dedupe keys allowed
    _insert(engine, 3, ", dedupe_key", ", 'dup'")
    with pytest.raises(IntegrityError):
        _insert(engine, 4, ", dedupe_key", ", 'dup'")

    _migrate(engine, "downgrade", "0001")
    assert not NEW_COLS & _cols(engine).keys()
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM jobs")).scalar() == 3

    _migrate(engine, "upgrade", "head")  # downgrade-safe: re-upgrade works
    assert NEW_COLS <= _cols(engine).keys()
