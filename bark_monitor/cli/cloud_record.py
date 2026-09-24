"""Record to the hosted cloud, no local bot needed.

The entry point for hosted users: recording syncs to the cloud and
control/notifications happen through the cloud Matrix bot — no
Telegram/Matrix credentials or bot account on this device. The
command poller applies `!stop`/`!start`/`!pause`/`!unpause` sent in
the registered DM (see bark_monitor.cloud_control).

Zero-setup by design: a missing config file is created with default
folders (``load_or_bootstrap_parameters``), and when no pairing is
found the pairing wizard runs *inside this process*
(``cloud_pair_gui.run_wizard``). Under the snap daemon or docker the
recorder is a service, so pairing is a URL in the logs and in
``pairing-url.txt`` next to the config (no admin password to read)
— not a second command the user has to launch.

The wizard also runs again mid-flight: when the dashboard resets the
pairing (``unpair_device`` server-side), the command poller's next
request gets a 401, the recorder stops, drops the saved token, and
the wizard starts over — a headless device can be moved to a new
account or server entirely from the cloud.
"""

import logging
import os
from pathlib import Path

from bark_monitor import logger
from bark_monitor.cli.build_sync import build_sync_service
from bark_monitor.cli.cloud_pair_gui import WIZARD_LAN_PORT, run_wizard
from bark_monitor.cli.get_param import (
    Parameters,
    load_or_bootstrap_parameters,
)
from bark_monitor.cloud_control import CommandPoller
from bark_monitor.recorders.yamnet_recorder import YamnetRecorder


def _pair_if_needed(parameters: Parameters, config_path: Path) -> Parameters:
    """Run the wizard when no device token exists, then re-read the config.

    Wizard visibility: a desktop session gets localhost plus an opened
    browser; anything without one (snap daemon, docker, SSH) binds all
    interfaces on a fixed port — ``http://<device>:8899`` from any
    browser on the network, no secret path: the one-time pairing code
    is the secret (predictability is the point on a headless Pi). The
    URL also lands in ``pairing-url.txt`` next to the config file — a
    plain ``cat`` of it needs no admin password, while reading a snap
    service's journal (``snap logs``) can.
    ``BARK_MONITOR_PAIR_HOST`` overrides the bind address — docker
    needs it to expose the wizard on a published port, and then
    ``BARK_MONITOR_PAIR_PORT`` pins that port (0 keeps the automatic
    choice, which cannot be published).
    """
    cloud = parameters.cloud_parameters
    if cloud is not None and cloud.device_token is not None:
        return parameters
    if "BARK_MONITOR_PAIR_HOST" in os.environ:
        host = os.environ["BARK_MONITOR_PAIR_HOST"]
        port = int(os.environ.get("BARK_MONITOR_PAIR_PORT", "0"))
        open_browser = False
    elif os.environ.get("DISPLAY"):
        host, port, open_browser = "127.0.0.1", 0, True
    else:
        host, port, open_browser = "0.0.0.0", WIZARD_LAN_PORT, False
    logger.info("No cloud pairing found: starting the pairing wizard.")
    paired = run_wizard(
        config_path,
        host=host,
        port=port,
        open_browser=open_browser,
        success_note="Recording starts now; you can close this page.",
        url_file=config_path.parent / "pairing-url.txt",
    )
    if not paired:
        raise RuntimeError(
            "Pairing did not complete. Start bark-monitor-cloud-record"
            " again (or restart the service) to retry."
        )
    parameters = Parameters.read(config_path)
    cloud = parameters.cloud_parameters
    if cloud is None or cloud.device_token is None:
        raise RuntimeError(
            "The pairing wizard succeeded but no device token was saved"
            " — please report this as a bug."
        )
    return parameters


def _clear_device_token(config_path: Path) -> None:
    """Drop the saved device token so the next start re-pairs.

    The server_url survives (the wizard overwrites it on pairing), so
    a re-pair against the same cloud keeps the rest of the config.
    """
    saved = Parameters.read(config_path)
    if saved.cloud_parameters is not None:
        saved.cloud_parameters.device_token = None
        saved.save(config_path)


def main() -> None:
    # Headless entry point: without this, only WARNING+ ever reaches the
    # console and "Recording started"/"detected <label>" stay invisible.
    logging.basicConfig(level=logging.INFO)

    parameters, config_path = load_or_bootstrap_parameters()
    recorder: YamnetRecorder | None = None
    poller: CommandPoller | None = None
    try:
        while True:
            parameters = _pair_if_needed(parameters, config_path)
            cloud = parameters.cloud_parameters
            assert cloud is not None

            sync_service = build_sync_service(parameters)
            device_token = cloud.device_token
            assert device_token is not None

            recorder = YamnetRecorder(
                sync=sync_service,
                output_folder=parameters.output_folder,
                sampling_time_bark_seconds=parameters.sampling_time_bark_seconds,
                http_url=parameters.thingsboard_uri,
                framerate=parameters.microphone_framerate,
            )

            poller = CommandPoller(
                server_url=cloud.server_url,
                device_token=device_token,
                recorder=recorder,
                wait=cloud.command_wait_seconds,
                retry_delay=cloud.command_retry_delay_seconds,
            )
            poller.start()

            logger.info("Recording to the cloud; Ctrl-C to stop")
            recorder.record()

            # Blocks until the cloud rejects the token: the pairing
            # was reset from the dashboard, so re-pair and go on.
            poller.revoked.wait()

            logger.warning(
                "The cloud rejected this device's token (its pairing was"
                " reset from the dashboard). Stopping recording and"
                " starting the pairing wizard again."
            )
            poller.stop()
            if recorder.running:
                recorder.stop()
            _clear_device_token(config_path)
            parameters = Parameters.read(config_path)
    except KeyboardInterrupt:
        logger.info("Stopping")
        if recorder is not None and recorder.running:
            recorder.stop()
        if poller is not None:
            poller.stop()


if __name__ == "__main__":
    main()
