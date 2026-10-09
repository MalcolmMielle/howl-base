"""Device-side cloud control: long-poll for recorder commands.

The cloud Matrix bot writes control commands (``!stop`` and friends in
a registered DM) into its ``commands`` table; this poller holds a
``GET /devices/commands?wait=…`` request open, so a command applies
within one round-trip of being sent, and maps it onto the recorder's
existing control surface:

- ``pause``/``unpause`` set ``BaseRecorder.is_paused`` (already
  honored by the record loop),
- ``stop`` finalizes and syncs the recording,
- ``start`` spawns a fresh record thread — restartable in process.

The poller runs for the life of the program, *including while paused
or stopped*: otherwise a stopped recorder could never be restarted.
It is a daemon thread and never raises into the recorder — a cloud
outage only means control is unavailable, never that recording stops.
The one non-transient failure is a 401: the device token no longer
exists server-side (the pairing was reset from the dashboard), so the
poller stops retrying and sets ``revoked`` for the recorder to
re-run its pairing wizard.
"""

import threading
from typing import Any, Callable

import requests

from bark_events import DeviceState

from bark_monitor import logger
from bark_monitor.recorders.base_recorder import BaseRecorder


class CommandPoller(threading.Thread):
    """Long-poll the cloud for commands and apply them to the recorder."""

    def __init__(
        self,
        server_url: str,
        device_token: str,
        recorder: BaseRecorder,
        wait: int = 25,
        retry_delay: float = 5.0,
        timeout: float | None = None,
    ) -> None:
        """
        :param wait: seconds to hold the long-poll open. Clamped to 30,
            the server's maximum for the ``wait`` query param — a
            command still applies within one round-trip of arrival;
            this only bounds how often an idle device reconnects.
        :param retry_delay: seconds to wait before re-polling after a
            failed request (cloud unreachable, 5xx, ...).
        :param timeout: HTTP timeout for one poll. Defaults to
            ``wait`` plus a 10s margin for the response round-trip.
        """
        super().__init__(daemon=True, name="cloud-command-poller")
        self._server = server_url.rstrip("/")
        self._token = device_token
        self._recorder = recorder
        self._wait = min(wait, 30)
        self._retry_delay = retry_delay
        self._timeout = self._wait + 10.0 if timeout is None else timeout
        self._stopped = threading.Event()
        # Set when the cloud rejects the token (401): the pairing was
        # reset from the dashboard, and the recorder reacts by
        # re-running the pairing wizard (see cloud_record.main).
        self.revoked = threading.Event()

    def stop(self) -> None:
        self._stopped.set()

    def run(self) -> None:
        logger.info("cloud command poller started")
        while not self._stopped.is_set():
            try:
                commands = self._fetch()
                for command in commands:
                    self.apply(command)
            except requests.HTTPError as error:
                response = error.response
                if response is not None and response.status_code == 401:
                    # Definitive, not transient: the token no longer
                    # exists server-side. Retrying can never succeed.
                    logger.warning(
                        "cloud rejected the device token — the pairing"
                        " was reset from the dashboard. Re-pairing is"
                        " required."
                    )
                    self.revoked.set()
                    return
                self._retry(error)
            except Exception as error:  # noqa: BLE001
                self._retry(error)

    def _retry(self, error: Exception) -> None:
        logger.warning(
            f"cloud command poll failed, retrying in"
            f" {self._retry_delay}s: {error}"
        )
        self._stopped.wait(self._retry_delay)

    def _fetch(self) -> list[str]:
        response = requests.get(
            f"{self._server}/devices/commands",
            params={"wait": self._wait, "state": self._state().value},
            headers={"Authorization": f"Bearer {self._token}"},
            timeout=self._timeout,
        )
        response.raise_for_status()
        return list(response.json()["commands"])

    def _state(self) -> DeviceState:
        """The recorder's current state, reported with every poll.

        The poller runs in the recorder's process, so this reads the
        same attributes ``apply`` writes. After a command is applied
        the loop re-polls immediately, so the cloud learns the new
        state within one round-trip of the change — dashboard buttons
        then reflect it. The values come from the shared
        ``bark_events.DeviceState``: the device and the cloud agree on
        the strings once, here.
        """
        if not self._recorder.running:
            return DeviceState.STOPPED
        if self._recorder.is_paused:
            return DeviceState.PAUSED
        return DeviceState.RECORDING

    def apply(self, command: str) -> None:
        """Map one cloud command onto the recorder control surface.

        Idempotent: start while running / stop while stopped are
        no-ops, same as the device-side bot behaved.
        """
        recorder: Any = self._recorder
        action: Callable[[], None]
        if command == "pause":
            recorder.is_paused = True
            logger.info("cloud command: paused")
            return
        if command == "unpause":
            recorder.is_paused = False
            logger.info("cloud command: unpaused")
            return
        if command == "start":
            if recorder.running:
                logger.info("cloud command: start (already running)")
                return
            action = recorder.record
            name = "started"
        elif command == "stop":
            if not recorder.running:
                logger.info("cloud command: stop (not running)")
                return
            action = recorder.stop
            name = "stopped"
        else:
            logger.warning(f"cloud command: unknown command {command!r}")
            return
        logger.info(f"cloud command: applying {command}")
        action()
        logger.info(f"cloud command: {name}")
