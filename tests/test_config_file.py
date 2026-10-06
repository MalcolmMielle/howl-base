import os
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterator
from unittest.mock import patch

from bark_monitor.cli.get_param import (
    CloudParameters,
    NextCloudParameters,
    Parameters,
    default_config_path,
    load_or_bootstrap_parameters,
)


@contextmanager
def without_env(*keys: str) -> Iterator[None]:
    """Remove env keys for the duration (patch.dict cannot: os.environ
    rejects None, and an empty string is still a set value)."""
    saved = {key: os.environ[key] for key in keys if key in os.environ}
    for key in keys:
        os.environ.pop(key, None)
    try:
        yield
    finally:
        os.environ.update(saved)
        for key in keys:
            if key not in saved:
                os.environ.pop(key, None)


class TestConfig(unittest.TestCase):
    def test_save_load_config(self) -> None:
        parameters = Parameters(
            accept_new_users=True,
            api_key="test_api_key",
            output_folder=Path("test/data"),
            config_folder=Path(""),
        )
        parameters.save(Path("tests/data/config.json"))

        new_parameters = Parameters.read(Path("tests/data/config.json"))

        self.assertEqual(new_parameters.output_folder, Path("test/data"))
        self.assertEqual(new_parameters.api_key, "test_api_key")
        self.assertEqual(new_parameters.accept_new_users, True)

    def test_next_cloud(self) -> None:
        parameters = Parameters(
            accept_new_users=True,
            api_key="test_api_key",
            output_folder=Path("test/data"),
            config_folder=Path(""),
            nextcloud_parameters=NextCloudParameters(
                user="user", server="server", passwd="passwd"
            ),
        )

        parameters.save(Path("tests/data/config_nc.json"))

    def test_cloud_command_parameters_round_trip(self) -> None:
        parameters = Parameters(
            output_folder=Path("test/data"),
            config_folder=Path(""),
            cloud_parameters=CloudParameters(
                server_url="https://cloud.example.com",
                device_token="token",
                command_wait_seconds=10,
                command_retry_delay_seconds=2.5,
            ),
        )
        parameters.save(Path("tests/data/config_cloud.json"))

        loaded = Parameters.read(Path("tests/data/config_cloud.json"))

        assert loaded.cloud_parameters is not None
        self.assertEqual(loaded.cloud_parameters.server_url, "https://cloud.example.com")
        self.assertEqual(loaded.cloud_parameters.device_token, "token")
        self.assertEqual(loaded.cloud_parameters.command_wait_seconds, 10)
        self.assertEqual(
            loaded.cloud_parameters.command_retry_delay_seconds, 2.5
        )


class TestDefaultConfigPath(unittest.TestCase):
    def test_snap_common_wins_when_set(self) -> None:
        with without_env("SNAP_COMMON", "SNAP_DATA", "SNAP_NAME", "XDG_DATA_HOME"):
            with patch.dict(
                os.environ,
                {
                    "SNAP_NAME": "bark-monitor",
                    "SNAP_COMMON": "/var/snap/bark-monitor/common",
                    "SNAP_DATA": "/var/snap/bark-monitor/x8",
                },
            ):
                self.assertEqual(
                    default_config_path(),
                    Path("/var/snap/bark-monitor/common/parameters.json"),
                )

    def test_another_snaps_environment_is_ignored(self) -> None:
        """A process inside a *different* snap has its own ``SNAP_COMMON``:
        writing there would corrupt that snap's data dir — use XDG."""
        with without_env("SNAP_COMMON", "SNAP_DATA", "SNAP_NAME", "XDG_DATA_HOME"):
            with patch.dict(
                os.environ,
                {
                    "SNAP_NAME": "some-ide",
                    "SNAP_COMMON": "/var/snap/some-ide/common",
                },
            ):
                with patch.dict(
                    os.environ, {"XDG_DATA_HOME": "/home/u/.local/share"}
                ):
                    self.assertEqual(
                        default_config_path(),
                        Path(
                            "/home/u/.local/share/bark-monitor/parameters.json"
                        ),
                    )

    def test_xdg_data_home_is_used_outside_the_snap(self) -> None:
        with without_env("SNAP_COMMON", "SNAP_DATA"):
            with patch.dict(
                os.environ, {"XDG_DATA_HOME": "/home/u/.local/share"}
            ):
                self.assertEqual(
                    default_config_path(),
                    Path("/home/u/.local/share/bark-monitor/parameters.json"),
                )


class TestLoadOrBootstrap(unittest.TestCase):
    """The zero-setup config path: a missing file is created, an
    existing one is read, --config-file wins over the default."""

    def _load(self, argv: list[str]):
        with patch.object(sys, "argv", ["bark-monitor", *argv]):
            return load_or_bootstrap_parameters()

    def test_missing_config_file_is_created_with_default_folders(self) -> None:
        with TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "parameters.json"
            parameters, path = self._load(
                ["--config-file", str(config_path)]
            )
            self.assertEqual(path, config_path)
            self.assertTrue(config_path.exists())
            # Default folders land next to the config; recordings go to
            # outputs/ beside it.
            self.assertEqual(parameters.output_folder, Path(tmp) / "outputs")
            self.assertEqual(parameters.config_folder, Path(tmp))
            # A second run reads the file it just created.
            again, _ = self._load(["--config-file", str(config_path)])
            self.assertEqual(again.output_folder, Path(tmp) / "outputs")

    def test_existing_config_file_is_read_not_overwritten(self) -> None:
        with TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "parameters.json"
            parameters = self._load(["--config-file", str(config_path)])[0]
            parameters.cloud_parameters = CloudParameters(
                server_url="https://cloud.example.com", device_token="tok"
            )
            parameters.save(config_path)
            loaded, _ = self._load(["--config-file", str(config_path)])
            assert loaded.cloud_parameters is not None
            self.assertEqual(loaded.cloud_parameters.device_token, "tok")

    def test_without_config_file_flag_the_default_path_is_used(self) -> None:
        with TemporaryDirectory() as tmp:
            with without_env("SNAP_COMMON", "SNAP_DATA", "XDG_DATA_HOME"):
                # Point the default straight into the temp dir.
                with patch.object(
                    Path,
                    "home",
                    staticmethod(lambda: Path(tmp)),
                ):
                    parameters, path = self._load([])
            self.assertEqual(
                path, Path(tmp) / ".local/share/bark-monitor/parameters.json"
            )
            self.assertTrue(path.exists())
            self.assertEqual(
                parameters.output_folder,
                path.parent / "outputs",
            )
