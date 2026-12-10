import pytest

from src import socket_client
from src.socket_client import RouterError, check_response


def test_ok_response_is_returned():
    assert check_response({"status": "ok", "partial": False}) == {"status": "ok", "partial": False}


@pytest.mark.parametrize("code", ["TOO_MANY_REQUESTS", "UPSTREAM_FAILED"])
def test_transient_router_errors_are_retryable(code):
    with pytest.raises(ConnectionError):
        check_response({"status": "error", "code": code, "message": "x"})


@pytest.mark.parametrize("code", ["INVALID_ARG", "INTERNAL", None])
def test_permanent_router_errors_are_not_retryable(code):
    with pytest.raises(RouterError) as exc:
        check_response({"status": "error", "code": code, "message": "bad id"})
    assert not isinstance(exc.value, ConnectionError)


def test_send_request_does_not_retry_invalid_arg(monkeypatch):
    calls = []

    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def settimeout(self, _):
            pass

    def fake_connect(*args, **kwargs):
        calls.append(1)
        return FakeSocket()

    monkeypatch.setattr(socket_client.socket, "create_connection", fake_connect)
    monkeypatch.setattr(socket_client, "send_frame", lambda sock, payload: True)
    monkeypatch.setattr(
        socket_client, "read_frame",
        lambda sock: '{"status":"error","code":"INVALID_ARG","message":"every chunk id must be a valid UUID"}',
    )

    with pytest.raises(RouterError):
        socket_client.send_request({"op": "batch_insert", "chunks": []})
    assert len(calls) == 1
