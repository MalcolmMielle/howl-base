import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Self, TypeVar

import jsonpickle
import tyro

T = TypeVar("T")


def parse_cli_args(config_class: type[T]) -> T:
    """Parse command line arguments, either from ``--config-file`` or interactively.

    Handles the command line argument parsing shared by the CLI entry points:
    a parameter set is either loaded from the file following ``--config-file``
    or built interactively with `tyro`. Without ``--config-file``, `tyro.cli` is
    invoked which will print help and exit when ``--help`` is used, so the
    argument indexing below never fails in that case.
    """
    if "--config-file" in sys.argv:
        return config_class.read(Path(sys.argv[sys.argv.index("--config-file") + 1]))
    return tyro.cli(config_class)


@dataclass(kw_only=True)
class MatrixParameters:
    homeserver: str
    user_id: str
    password: str


@dataclass(kw_only=True)
class NextCloudParameters:
    server: str
    user: str
    passwd: str


@dataclass(kw_only=True)
class CloudParameters:
    server_url: str
    device_token: str | None = None
    """Token from pairing; None until `bark-monitor-cloud-pair` ran."""
    command_wait_seconds: int = 25
    """Seconds to hold the cloud command long-poll open (max 30)."""
    command_retry_delay_seconds: float = 5.0
    """Seconds to wait before re-polling after a failed request."""


@dataclass(kw_only=True)
class ThingsBoardParameters:
    thingsboard_ip: str
    thingsboard_port: int
    thingsboard_device_token: str

    def __post_init__(self) -> None:
        self.things_board_url = (
            "http://"
            + self.thingsboard_ip
            + ":"
            + str(self.thingsboard_port)
            + "/api/v1/"
            + self.thingsboard_device_token
            + "/telemetry"
        )


@dataclass(kw_only=True)
class Parameters:
    output_folder: Path
    config_folder: Path

    api_key: str | None = None
    config_file: Path | None = None
    microphone_framerate: int = 16000
    sampling_time_bark_seconds: int = 1
    accept_new_users: bool = False
    google_creds: str | None = None

    matrix_parameters: MatrixParameters | None = None

    nextcloud_parameters: NextCloudParameters | None = None
    """Nextcloud parameters"""

    thingsboard_parameters: ThingsBoardParameters | None = None
    """Thingboard parameters"""

    cloud_parameters: CloudParameters | None = None
    """Hosted bark_monitor cloud (dashboard) parameters"""

    def __post_init__(self) -> None:
        self.output_folder.mkdir(parents=True, exist_ok=True)
        self.config_folder.mkdir(parents=True, exist_ok=True)
        self.save(self.config_folder / "parameters.json")

    @property
    def thingsboard_uri(self) -> str | None:
        if self.thingsboard_parameters is not None:
            return self.thingsboard_parameters.things_board_url
        return None

    def save(self, path: Path) -> None:
        encoded = jsonpickle.encode(self)
        assert encoded is not None
        with open(path, "w") as outfile:
            outfile.write(encoded)

    @classmethod
    def read(cls, path: Path) -> Self:
        with open(path, "r") as file:
            lines = file.read()
            parameters: Parameters = jsonpickle.decode(lines)  # type: ignore
        return parameters
