"""_pair_if_needed — the auto-pairing step of bark-monitor-cloud-record."""

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

try:  # only when the portaudio C module loads; some environments
    import pyaudio  # noqa: F401  cannot (conflicting libstdc++), and
except Exception:  # _pair_if_needed does not touch it: stub it out.
    sys.modules["pyaudio"] = MagicMock()

from bark_monitor.cli import cloud_record, cloud_pair  # noqa: E402
from bark_monitor.cli.cloud_record import _pair_if_needed  # noqa: E402
from bark_monitor.cli.get_param import (  # noqa: E402
    CloudParameters,
    Parameters,
)


class TestPairIfNeeded(unittest.TestCase):
    def _unpaired(self, folder: Path) -> Parameters:
        parameters = Parameters(
            output_folder=folder / "out", config_folder=folder / "config"
        )
        parameters.cloud_parameters = CloudParameters(
            server_url="https://cloud.example.com"
        )
        return parameters

    def test_paired_parameters_pass_through_untouched(self) -> None:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            parameters = self._unpaired(folder)
            assert parameters.cloud_parameters is not None
            parameters.cloud_parameters.device_token = "tok123"
            with patch.object(cloud_record, "run_wizard") as wizard:
                result = _pair_if_needed(parameters, folder / "parameters.json")
            wizard.assert_not_called()
            self.assertIs(result, parameters)

    def test_unpaired_runs_the_wizard_and_reloads_the_token(self) -> None:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            parameters = self._unpaired(folder)
            config_path = folder / "parameters.json"
            parameters.save(config_path)

            def fake_wizard(config_path: Path, **kwargs: object) -> bool:
                # The real wizard writes the token through pair_and_save;
                # imitate it, then report success.
                cloud_pair.pair_and_save(
                    config_path, "https://cloud.example.com", "ABC12345"
                )
                return True

            with patch.object(
                cloud_pair, "pair_with_cloud", return_value="tok123"
            ):
                with patch.object(
                    cloud_record, "run_wizard", side_effect=fake_wizard
                ) as wizard:
                    result = _pair_if_needed(parameters, config_path)
            wizard.assert_called_once()
            assert result.cloud_parameters is not None
            self.assertEqual(result.cloud_parameters.device_token, "tok123")
            self.assertEqual(
                result.cloud_parameters.server_url, "https://cloud.example.com"
            )

    def test_wizard_that_did_not_pair_raises(self) -> None:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            parameters = self._unpaired(folder)
            with patch.object(
                cloud_record, "run_wizard", return_value=False
            ):
                with self.assertRaises(RuntimeError):
                    _pair_if_needed(parameters, folder / "parameters.json")

    def test_headless_wizard_binds_the_fixed_lan_port(self) -> None:
        """The headless service wizard must live on the predictable
        address: 0.0.0.0, the fixed port, and the URL file next to
        the config (run_wizard drops the secret path itself)."""
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            config_path = folder / "parameters.json"
            self._unpaired(folder).save(config_path)
            with patch.dict(os.environ):
                os.environ.pop("BARK_MONITOR_PAIR_HOST", None)
                os.environ.pop("BARK_MONITOR_PAIR_PORT", None)
                os.environ.pop("DISPLAY", None)
                with patch.object(
                    cloud_record, "run_wizard", return_value=False
                ) as wizard:
                    with self.assertRaises(RuntimeError):
                        _pair_if_needed(Parameters.read(config_path), config_path)
            kwargs = wizard.call_args.kwargs
            self.assertEqual(kwargs["host"], "0.0.0.0")
            self.assertEqual(kwargs["port"], cloud_record.WIZARD_LAN_PORT)
            self.assertEqual(kwargs["url_file"], folder / "pairing-url.txt")


class TestClearDeviceToken(unittest.TestCase):
    """_clear_device_token — what cloud_record.main does when the cloud
    rejected the token, so the next _pair_if_needed runs the wizard."""

    def _paired(self, folder: Path) -> Parameters:
        parameters = Parameters(
            output_folder=folder / "out", config_folder=folder / "config"
        )
        parameters.cloud_parameters = CloudParameters(
            server_url="https://cloud.example.com", device_token="tok123"
        )
        return parameters

    def test_clears_only_the_token(self) -> None:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            config_path = folder / "parameters.json"
            self._paired(folder).save(config_path)

            cloud_record._clear_device_token(config_path)

            reloaded = Parameters.read(config_path)
            assert reloaded.cloud_parameters is not None
            self.assertIsNone(reloaded.cloud_parameters.device_token)
            # The server URL survives so re-pairing the same cloud
            # keeps the rest of the config intact.
            self.assertEqual(
                reloaded.cloud_parameters.server_url,
                "https://cloud.example.com",
            )

    def test_cleared_token_retriggers_the_wizard(self) -> None:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            config_path = folder / "parameters.json"
            self._paired(folder).save(config_path)
            cloud_record._clear_device_token(config_path)

            # The wizard "fails" here (returns False) — what matters
            # is that it runs at all now that the token is gone.
            with patch.object(
                cloud_record, "run_wizard", return_value=False
            ) as wizard:
                with self.assertRaises(RuntimeError):
                    _pair_if_needed(
                        Parameters.read(config_path), config_path
                    )
            wizard.assert_called_once()


if __name__ == "__main__":
    unittest.main()
