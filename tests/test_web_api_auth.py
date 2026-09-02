import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from bark_monitor.cli.web_service.fastapi_server import (
    API_TOKEN_HEADER,
    fasdtapi_webserver,
)
from bark_monitor.recorders.base_recorder import BaseRecorder


class _MockRecorder(BaseRecorder):
    """Minimal recorder instance: the web API only needs a few members.

    The test only exercises authentication, not the recording logic.
    """

    def __init__(self) -> None:
        self.running = False

    def record(self) -> None:
        self.running = True

    def stop(self) -> None:
        self.running = False

    def _record_loop(self) -> None:  # pragma: no cover - abstract stub
        raise NotImplementedError("abstract")


def _client(auth_token: str | None) -> TestClient:
    app = FastAPI()
    fasdtapi_webserver(
        app=app,
        recorder=_MockRecorder(),
        auth_token=auth_token,
    )
    return TestClient(app)


class TestWebApiAuth(unittest.TestCase):
    def test_all_endpoints_require_token(self) -> None:
        client = _client(auth_token="secret-token")

        for method, path in [
            ("post", "/start"),
            ("post", "/stop"),
            ("get", "/status"),
            ("get", "/daily_activities"),
            ("get", "/activities"),
            ("get", "/time_barked"),
        ]:
            response = getattr(client, method)(path)
            self.assertEqual(response.status_code, 401, msg=f"{method} {path}")

    def test_wrong_token_is_rejected(self) -> None:
        client = _client(auth_token="secret-token")
        response = client.get("/status", headers={API_TOKEN_HEADER: "not-the-token"})
        self.assertEqual(response.status_code, 401)

    def test_correct_token_is_accepted(self) -> None:
        client = _client(auth_token="secret-token")
        response = client.get("/status", headers={API_TOKEN_HEADER: "secret-token"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"result": False})

    def test_no_token_configured_allows_all(self) -> None:
        """Auth can be disabled by not configuring a token.

        This keeps the tests and localhost-only setups simple, but means
        anyone on the network can control the recorder: always set a
        token when binding to another host.
        """
        client = _client(auth_token=None)
        response = client.get("/status")
        self.assertEqual(response.status_code, 200)


if __name__ == "__main__":
    unittest.main()
