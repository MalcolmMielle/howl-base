import unittest
from pathlib import Path

from bark_monitor.cli.get_param import (
    CloudParameters,
    NextCloudParameters,
    Parameters,
)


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
