"""Per-client request limit (services/client_rate_limit.py) and the salt
used to identify clients (dependencies.resolve_usage_salt)."""

from types import SimpleNamespace

import pytest

from src.dependencies import get_client_limiter, resolve_usage_salt
from src.services.client_rate_limit import MAX_CLIENTS, ClientRateLimiter


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_off_by_default_allows_everything():
    limiter = ClientRateLimiter(0)
    assert not limiter.enabled
    assert all(limiter.check("a") is None for _ in range(1000))


def test_allows_n_per_minute_then_says_how_long_to_wait():
    clock = Clock()
    limiter = ClientRateLimiter(3, clock=clock)
    assert [limiter.check("a") for _ in range(3)] == [None, None, None]
    clock.t += 20
    assert limiter.check("a") == 40  # the oldest request leaves the window in 40 s
    clock.t += 40
    assert limiter.check("a") is None


def test_clients_are_counted_separately():
    limiter = ClientRateLimiter(1, clock=Clock())
    assert limiter.check("a") is None
    assert limiter.check("b") is None
    assert limiter.check("a") is not None


def test_refused_requests_do_not_count():
    clock = Clock()
    limiter = ClientRateLimiter(2, clock=clock)
    limiter.check("a")
    limiter.check("a")
    for _ in range(50):
        assert limiter.check("a") is not None
    clock.t += 60
    assert limiter.check("a") is None


def test_memory_is_bounded():
    limiter = ClientRateLimiter(1, clock=Clock())
    for i in range(MAX_CLIENTS + 50):
        limiter.check(f"c{i}")
    assert len(limiter._hits) == MAX_CLIENTS


@pytest.fixture
def limited_app(test_app):
    shared = ClientRateLimiter(2)  # one limiter for every request, as in the app
    test_app.dependency_overrides[get_client_limiter] = lambda: shared
    yield test_app
    test_app.dependency_overrides.pop(get_client_limiter, None)


def test_endpoints_return_429_with_retry_after(limited_app, client):
    ok = [client.post("/api/search", json={"question": "theft"}) for _ in range(2)]
    assert [r.status_code for r in ok] == [200, 200]
    # Every /api route shares the allowance, cached answers included.
    refused = client.post("/api/ask", json={"question": "theft"})
    assert refused.status_code == 429
    assert 1 <= int(refused.headers["Retry-After"]) <= 60
    assert "Too many requests" in refused.json()["detail"]


def test_health_is_never_limited(limited_app, client):
    for _ in range(5):
        client.post("/api/search", json={"question": "theft"})
    assert client.get("/health").status_code in (200, 503)


class FakeSSM:
    def __init__(self, value=None, error=None):
        self.value, self.error, self.calls = value, error, []

    def get_parameter(self, Name, WithDecryption):
        self.calls.append((Name, WithDecryption))
        if self.error:
            raise self.error
        return {"Parameter": {"Value": self.value}}


def settings(**kw):
    base = {"usage_salt": "legal-rag", "usage_salt_ssm_param": "", "aws_region": "ap-south-1"}
    return SimpleNamespace(**{**base, **kw})


def test_salt_from_env_when_no_parameter():
    assert resolve_usage_salt(settings(usage_salt="local")) == "local"


def test_salt_from_ssm_decrypted():
    ssm = FakeSSM("s3cret")
    assert resolve_usage_salt(settings(usage_salt_ssm_param="/legal-rag/usage_salt"), ssm) == "s3cret"
    assert ssm.calls == [("/legal-rag/usage_salt", True)]


@pytest.mark.parametrize("ssm", [FakeSSM(error=RuntimeError("denied")), FakeSSM(value="")])
def test_salt_falls_back_when_ssm_fails(ssm):
    # Limits keep working (with the configured salt) rather than failing.
    assert resolve_usage_salt(settings(usage_salt_ssm_param="/x"), ssm) == "legal-rag"
