import pytest
from fastapi import HTTPException
from starlette.requests import Request

from pr_review.web import ratelimit
from pr_review.web.ratelimit import RateLimiter

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def req(peer: str = "1.2.3.4", xff: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", xff.encode())] if xff else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1)})


def make(**kw: object) -> tuple[RateLimiter, Clock]:
    clock = Clock()
    return RateLimiter(clock=clock, **kw), clock  # type: ignore[arg-type]


async def test_under_and_over_limit_with_retry_after() -> None:
    rl, _ = make(ip_limit=2, window_seconds=30)
    await rl.check_ip(req())
    await rl.check_ip(req())
    with pytest.raises(HTTPException) as e:
        await rl.check_ip(req())
    assert e.value.status_code == 429
    assert e.value.headers is not None
    assert e.value.headers["Retry-After"] == "15"  # one token per 15s


async def test_refill_after_time_passes() -> None:
    rl, clock = make(ip_limit=1, window_seconds=10)
    await rl.check_ip(req())
    with pytest.raises(HTTPException):
        await rl.check_ip(req())
    clock.t += 5
    with pytest.raises(HTTPException) as e:
        await rl.check_ip(req())
    assert e.value.headers is not None and e.value.headers["Retry-After"] == "5"
    clock.t += 5
    await rl.check_ip(req())


async def test_ip_and_installation_independent() -> None:
    rl, _ = make(ip_limit=1, installation_limit=1)
    await rl.check_ip(req("1.1.1.1"))
    await rl.check_ip(req("2.2.2.2"))
    await rl.check_installation(1)
    await rl.check_installation(2)
    with pytest.raises(HTTPException):
        await rl.check_installation(1)
    with pytest.raises(HTTPException):
        await rl.check_ip(req("1.1.1.1"))


async def test_xff_ignored_unless_trusted() -> None:
    rl, _ = make(ip_limit=1, trusted_proxies=["10.0.0.1"])
    # untrusted peer: spoofed XFF cannot evade the limit
    await rl.check_ip(req("9.9.9.9", xff="5.5.5.1"))
    with pytest.raises(HTTPException):
        await rl.check_ip(req("9.9.9.9", xff="5.5.5.2"))
    # trusted proxy: XFF client is the key; a client-injected left entry is ignored
    assert rl.client_ip(req("10.0.0.1", xff="6.6.6.6, 7.7.7.7")) == "7.7.7.7"
    assert rl.client_ip(req("10.0.0.1", xff="7.7.7.7, 10.0.0.1")) == "7.7.7.7"
    assert rl.client_ip(req("10.0.0.1")) == "10.0.0.1"
    await rl.check_ip(req("10.0.0.1", xff="7.7.7.7"))
    await rl.check_ip(req("10.0.0.1", xff="8.8.8.8"))  # different client, own bucket
    with pytest.raises(HTTPException):
        await rl.check_ip(req("10.0.0.1", xff="7.7.7.7"))


async def test_buckets_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ratelimit, "MAX_BUCKETS", 5)
    rl, clock = make(installation_limit=2, window_seconds=10)
    for i in range(5):
        await rl.check_installation(i)
    clock.t += 10  # all refilled
    await rl.check_installation(99)
    assert len(rl._buckets) == 1
