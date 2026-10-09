import unittest
from unittest.mock import MagicMock, patch

import requests

from bark_monitor.cloud_control import CommandPoller


class FakeRecorder:
    """Records what the poller does to the recorder control surface."""

    def __init__(self) -> None:
        self.running = False
        self.is_paused = False
        self.calls: list[str] = []

    def record(self) -> None:
        self.running = True
        self.calls.append("record")

    def stop(self) -> None:
        self.running = False
        self.calls.append("stop")


class TestCommandPollerApply(unittest.TestCase):
    def setUp(self) -> None:
        self.recorder = FakeRecorder()
        self.poller = CommandPoller(
            server_url="http://cloud.example.com",
            device_token="token",
            recorder=self.recorder,  # type: ignore[arg-type]
        )

    def _apply(self, command: str) -> list[str]:
        self.poller.apply(command)
        return self.recorder.calls

    def test_start_when_stopped(self) -> None:
        self.assertEqual(self._apply("start"), ["record"])
        self.assertTrue(self.recorder.running)

    def test_start_when_running_is_noop(self) -> None:
        self.recorder.running = True
        self.assertEqual(self._apply("start"), [])

    def test_stop_when_running(self) -> None:
        self.recorder.running = True
        self.assertEqual(self._apply("stop"), ["stop"])
        self.assertFalse(self.recorder.running)

    def test_stop_when_stopped_is_noop(self) -> None:
        self.assertEqual(self._apply("stop"), [])

    def test_pause_and_unpause(self) -> None:
        self._apply("pause")
        self.assertTrue(self.recorder.is_paused)
        self._apply("unpause")
        self.assertFalse(self.recorder.is_paused)

    def test_unknown_command_ignored(self) -> None:
        self.assertEqual(self._apply("explode"), [])
        self.assertFalse(self.recorder.is_paused)
        self.assertFalse(self.recorder.running)

    def test_pause_applies_without_running(self) -> None:
        # A stopped recorder can still be paused/unpaused: the record
        # loop checks is_paused, and the flag must survive restarts.
        self._apply("pause")
        self.recorder.record()
        self.assertTrue(self.recorder.running)
        self.assertTrue(self.recorder.is_paused)


class TestCommandPollerParameters(unittest.TestCase):
    """The poll timings are constructor parameters, not constants."""

    def test_defaults(self) -> None:
        poller = CommandPoller("http://cloud.example.com", "token", FakeRecorder())
        self.assertEqual(poller._wait, 25)
        self.assertEqual(poller._retry_delay, 5.0)
        self.assertEqual(poller._timeout, 35.0)  # wait + 10s margin

    def test_custom_values(self) -> None:
        poller = CommandPoller(
            "http://cloud.example.com",
            "token",
            FakeRecorder(),
            wait=10,
            retry_delay=1.5,
        )
        self.assertEqual(poller._wait, 10)
        self.assertEqual(poller._retry_delay, 1.5)
        self.assertEqual(poller._timeout, 20.0)

    def test_wait_clamped_to_server_maximum(self) -> None:
        # The server rejects wait > 30 with 422; the poller clamps
        # instead of erroring on every request.
        poller = CommandPoller(
            "http://cloud.example.com", "token", FakeRecorder(), wait=120
        )
        self.assertEqual(poller._wait, 30)

    def test_explicit_timeout_not_derived(self) -> None:
        poller = CommandPoller(
            "http://cloud.example.com", "token", FakeRecorder(), timeout=3.0
        )
        self.assertEqual(poller._timeout, 3.0)


class TestCommandPollerState(unittest.TestCase):
    """The poller reports what the recorder is doing with every poll:
    the dashboard's buttons reflect that state."""

    def _params_for(self, recorder: FakeRecorder) -> dict:
        poller = CommandPoller(
            server_url="http://cloud.example.com",
            device_token="token",
            recorder=recorder,  # type: ignore[arg-type]
        )
        response = MagicMock()
        response.json.return_value = {"commands": []}
        with patch(
            "bark_monitor.cloud_control.requests.get",
            return_value=response,
        ) as get:
            poller._fetch()
        return get.call_args.kwargs["params"]

    def test_stopped_reported(self) -> None:
        params = self._params_for(FakeRecorder())
        self.assertEqual(params["state"], "stopped")

    def test_recording_reported(self) -> None:
        recorder = FakeRecorder()
        recorder.running = True
        params = self._params_for(recorder)
        self.assertEqual(params["state"], "recording")

    def test_paused_reported(self) -> None:
        recorder = FakeRecorder()
        recorder.running = True
        recorder.is_paused = True
        params = self._params_for(recorder)
        self.assertEqual(params["state"], "paused")


class TestCommandPollerRevoked(unittest.TestCase):
    """A 401 means the pairing was reset from the dashboard: the poller
    must stop retrying and signal ``revoked`` so the recorder can
    re-pair. Everything else stays a retried transient failure."""

    def setUp(self) -> None:
        self.recorder = FakeRecorder()
        self.poller = CommandPoller(
            server_url="http://cloud.example.com",
            device_token="token",
            recorder=self.recorder,  # type: ignore[arg-type]
            retry_delay=0,
        )

    def _http_error(self, status: int) -> requests.HTTPError:
        return requests.HTTPError(f"{status}", response=MagicMock(status_code=status))

    def test_401_sets_revoked_and_stops_polling(self) -> None:
        with patch(
            "bark_monitor.cloud_control.requests.get",
            side_effect=self._http_error(401),
        ):
            self.poller.run()
        self.assertTrue(self.poller.revoked.is_set())

    def test_server_error_is_retried_not_revoked(self) -> None:
        calls: list[int] = []

        def failing_get(*args: object, **kwargs: object) -> None:
            calls.append(1)
            self.poller.stop()  # end the loop after the first attempt
            raise self._http_error(503)

        with patch(
            "bark_monitor.cloud_control.requests.get", side_effect=failing_get
        ):
            self.poller.run()
        self.assertFalse(self.poller.revoked.is_set())
        self.assertEqual(len(calls), 1)

    def test_connection_error_is_retried_not_revoked(self) -> None:
        calls: list[int] = []

        def failing_get(*args: object, **kwargs: object) -> None:
            calls.append(1)
            self.poller.stop()
            raise requests.ConnectionError("cloud unreachable")

        with patch(
            "bark_monitor.cloud_control.requests.get", side_effect=failing_get
        ):
            self.poller.run()
        self.assertFalse(self.poller.revoked.is_set())
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
