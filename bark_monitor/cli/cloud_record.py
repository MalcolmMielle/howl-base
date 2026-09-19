"""Record to the hosted cloud, no local bot needed.

The entry point for hosted users: recording syncs to the cloud and
control/notifications happen through the cloud Matrix bot — no
Telegram/Matrix credentials or bot account on this device. The
command poller applies `!stop`/`!start`/`!pause`/`!unpause` sent in
the registered DM (see bark_monitor.cloud_control).
"""

import logging
import time

from bark_monitor import logger
from bark_monitor.cli.build_sync import build_sync_service
from bark_monitor.cli.get_param import Parameters, parse_cli_args
from bark_monitor.cloud_control import CommandPoller
from bark_monitor.recorders.yamnet_recorder import YamnetRecorder


def main() -> None:
    # Headless entry point: without this, only WARNING+ ever reaches the
    # console and "Recording started"/"detected <label>" stay invisible.
    logging.basicConfig(level=logging.INFO)

    parameters = parse_cli_args(Parameters)

    sync_service = build_sync_service(parameters)
    cloud = parameters.cloud_parameters
    if cloud is None or cloud.device_token is None:
        raise RuntimeError(
            "bark-monitor-cloud-record needs a paired cloud: run"
            " `bark-monitor-cloud-pair` first (see the cloud documentation)."
        )

    recorder = YamnetRecorder(
        sync=sync_service,
        output_folder=parameters.output_folder,
        sampling_time_bark_seconds=parameters.sampling_time_bark_seconds,
        http_url=parameters.thingsboard_uri,
        framerate=parameters.microphone_framerate,
    )

    poller = CommandPoller(
        server_url=cloud.server_url,
        device_token=cloud.device_token,
        recorder=recorder,
        wait=cloud.command_wait_seconds,
        retry_delay=cloud.command_retry_delay_seconds,
    )
    poller.start()

    logger.info("Recording to the cloud; Ctrl-C to stop")
    try:
        recorder.record()
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        logger.info("Stopping")
        if recorder.running:
            recorder.stop()
        poller.stop()


if __name__ == "__main__":
    main()
