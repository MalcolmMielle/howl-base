"""Pair this device with the hosted bark_monitor cloud.

Run once per device after creating it on the dashboard:

    bark-monitor-cloud-pair \
        --config-file parameters.json \
        --server-url https://cloud.example.com \
        --pairing-code ABC23456

Uses a stable machine uid (stored next to the config) so re-pairing
after a reinstall maps to the same cloud device.
"""

from dataclasses import dataclass
from pathlib import Path

import tyro
import uuid

from bark_monitor import logger
from bark_monitor.bark_cloud_sync import pair_with_cloud
from bark_monitor.cli.get_param import CloudParameters, Parameters


def stable_device_uid(config_path: Path) -> str:
    """Stable per-installation id, stored next to the config file."""
    uid_file = config_path.parent / "device_uid"
    if uid_file.exists():
        return uid_file.read_text().strip()
    uid = uuid.uuid4().hex
    uid_file.write_text(uid)
    return uid


def pair_and_save(
    config_path: Path,
    server_url: str,
    pairing_code: str,
    device_uid: str | None = None,
) -> str:
    """Claim a pairing code and persist the device token in the config.

    Shared by the pair CLI and the pairing wizard (cloud_pair_gui) so
    both write the config exactly the same way.
    """
    saved = Parameters.read(config_path)
    uid = device_uid or stable_device_uid(config_path)

    if saved.cloud_parameters is None:
        saved.cloud_parameters = CloudParameters(server_url=server_url)
    saved.cloud_parameters.server_url = server_url

    token = pair_with_cloud(server_url, pairing_code, uid)
    saved.cloud_parameters.device_token = token
    saved.save(config_path)
    return token


@dataclass(kw_only=True)
class PairParameters:
    config_file: Path
    server_url: str
    pairing_code: str
    device_uid: str | None = None
    """Defaults to the stable id stored next to the config file."""


def main() -> None:
    parameters = tyro.cli(PairParameters)
    pair_and_save(
        Path(parameters.config_file),
        parameters.server_url,
        parameters.pairing_code,
        parameters.device_uid,
    )
    logger.info("Paired with the bark_monitor cloud; token saved to config.")


if __name__ == "__main__":
    main()
