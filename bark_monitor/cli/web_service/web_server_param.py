import secrets
from dataclasses import dataclass

from bark_monitor.cli.get_param import Parameters


@dataclass(kw_only=True)
class WebServerParameters(Parameters):
    server_url: str = "127.0.0.1"
    """URL of the server running the API."""

    server_token: str | None = None
    """Token required by the web API requests.

    Generated and persisted on first run if not set: check the parameters
    file to retrieve it and configure the clients (e.g. the Flutter app).
    """

    other_origins: list[str] | None = None
    """Origins allowed to make requests to the API."""

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.server_token is None:
            # Only generate a token when the server is reachable from
            # other machines: a token the localhost web app does not know
            # about locks every existing client out of the API.
            if self.server_url not in ("127.0.0.1", "localhost"):
                self.server_token = secrets.token_urlsafe(32)
        if self.other_origins is None:
            self.other_origins = ["http://127.0.0.1:8080"]
