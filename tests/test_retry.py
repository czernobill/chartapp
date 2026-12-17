import pytest

from chartapp.errors import ProviderError, RateLimited
from chartapp.providers.base import with_retry


def test_retry_returns_after_rate_limit_with_growing_waits() -> None:
    calls = {"n": 0}
    waits: list[float] = []

    def flaky() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise RateLimited("x")
        return "ok"

    assert with_retry(flaky, attempts=3, base_delay=1.0, sleep=waits.append) == "ok"
    assert waits == [1.0, 2.0]


def test_retry_gives_up_after_attempts() -> None:
    def always() -> str:
        raise RateLimited("x")

    with pytest.raises(RateLimited):
        with_retry(always, attempts=2, base_delay=0.0, sleep=lambda _: None)


def test_retry_does_not_retry_other_errors() -> None:
    calls = {"n": 0}

    def broken() -> str:
        calls["n"] += 1
        raise ProviderError("kaputt")

    with pytest.raises(ProviderError):
        with_retry(broken, attempts=3, sleep=lambda _: None)
    assert calls["n"] == 1
