"""Build the sync service from saved parameters.

One shared selection so every CLI entry point gets the same behaviour:
cloud + Nextcloud compose (backup kept, cloud mirror added), cloud
alone works, and Nextcloud/Google alone keep working exactly as
before.
"""

from __future__ import annotations

from bark_monitor.bark_cloud_sync import BarkCloudSync, CompositeSync
from bark_monitor.base_sync import BaseSync
from bark_monitor.cli.get_param import Parameters
from bark_monitor.google_sync import GoogleSync
from bark_monitor.next_cloud_sync import NextCloudSync


def build_sync_service(parameters: Parameters) -> BaseSync:
    syncs: list[BaseSync] = []

    if parameters.nextcloud_parameters is not None:
        syncs.append(
            NextCloudSync(
                server=parameters.nextcloud_parameters.server,
                user=parameters.nextcloud_parameters.user,
                passwd=parameters.nextcloud_parameters.passwd,
            )
        )
    elif parameters.google_creds is not None:
        syncs.append(GoogleSync(credential_file=parameters.google_creds))

    if parameters.cloud_parameters is not None:
        cloud = parameters.cloud_parameters
        if cloud.device_token is None:
            raise RuntimeError(
                "Cloud configured but not paired: run "
                "`bark-monitor-cloud-pair --config-file <config> "
                "--pairing-code <CODE> --device-uid <UID>` first."
            )
        syncs.append(
            BarkCloudSync(
                server_url=cloud.server_url,
                device_token=cloud.device_token,
            )
        )

    if not syncs:
        raise RuntimeError(
            "Please provide nextcloud_parameters, google_creds, or "
            "cloud_parameters in the config"
        )
    if len(syncs) == 1:
        return syncs[0]
    return CompositeSync(syncs)
