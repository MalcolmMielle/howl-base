import os
import socket
import subprocess
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode

import requests

from bark_monitor import bark_cloud_sync
from bark_monitor.cli import cloud_pair, cloud_pair_gui
from bark_monitor.cli.cloud_pair import pair_and_save, stable_device_uid
from bark_monitor.cli.cloud_pair_gui import parse_pairing_input, run_wizard
from bark_monitor.cli.get_param import CloudParameters, Parameters


def _write_config(folder: Path) -> Path:
    """A minimal valid config file, as the recorder would have saved it."""
    parameters = Parameters(
        output_folder=folder / "out", config_folder=folder / "config"
    )
    config_path = folder / "parameters.json"
    parameters.save(config_path)
    return config_path


class TestParsePairingInput(unittest.TestCase):
    def test_bare_code_with_server(self) -> None:
        self.assertEqual(
            parse_pairing_input("ABC12345", "https://cloud.example.com"),
            ("https://cloud.example.com", "ABC12345"),
        )

    def test_bare_code_without_server_is_rejected(self) -> None:
        self.assertEqual(parse_pairing_input("ABC12345"), None)
        self.assertEqual(parse_pairing_input("ABC12345", "  "), None)

    def test_server_trailing_slash_is_stripped(self) -> None:
        self.assertEqual(
            parse_pairing_input("ABC12345", "https://cloud.example.com/"),
            ("https://cloud.example.com", "ABC12345"),
        )

    def test_pairing_link_fragment(self) -> None:
        self.assertEqual(
            parse_pairing_input("https://cloud.example.com/pair#ABC12345"),
            ("https://cloud.example.com", "ABC12345"),
        )

    def test_pairing_link_code_query_in_fragment(self) -> None:
        self.assertEqual(
            parse_pairing_input("https://cloud.example.com/pair#code=ABC12345"),
            ("https://cloud.example.com", "ABC12345"),
        )

    def test_pairing_link_code_query_param(self) -> None:
        self.assertEqual(
            parse_pairing_input("https://cloud.example.com/pair?code=ABC12345"),
            ("https://cloud.example.com", "ABC12345"),
        )

    def test_empty_input_is_rejected(self) -> None:
        self.assertEqual(parse_pairing_input("   "), None)
        self.assertEqual(parse_pairing_input("", "https://cloud.example.com"), None)


class TestPairAndSave(unittest.TestCase):
    def test_saves_token_and_server(self) -> None:
        with TemporaryDirectory() as tmp:
            config_path = _write_config(Path(tmp))
            with patch.object(
                cloud_pair, "pair_with_cloud", return_value="tok123"
            ) as fake_pair:
                token = pair_and_save(
                    config_path, "https://cloud.example.com", "ABC12345"
                )
            self.assertEqual(token, "tok123")
            fake_pair.assert_called_once_with(
                "https://cloud.example.com",
                "ABC12345",
                stable_device_uid(config_path),
            )
            saved = Parameters.read(config_path)
            assert saved.cloud_parameters is not None
            self.assertEqual(saved.cloud_parameters.device_token, "tok123")
            self.assertEqual(
                saved.cloud_parameters.server_url, "https://cloud.example.com"
            )


class TestWizardHttp(unittest.TestCase):
    """The wizard server end-to-end: form, 404s, pairing, shutdown."""

    TOKEN: str | None = None  # random secret path; "" in the LAN mode

    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config_path = _write_config(Path(self._tmp.name))
        self.state = cloud_pair_gui._WizardState(self.config_path, token=self.TOKEN)
        self.httpd = cloud_pair_gui.ThreadingHTTPServer(
            ("127.0.0.1", 0), cloud_pair_gui.make_handler(self.state)
        )
        self.state.server = self.httpd
        self.url = (
            f"http://127.0.0.1:{self.httpd.server_port}{self.state.base_path}/"
        )
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.httpd.server_close)

    def _get(self, path: str) -> tuple[int, str]:
        try:
            with urllib.request.urlopen(self.url + path, timeout=5) as response:
                return response.status, response.read().decode("utf-8")
        except HTTPError as error:
            return error.code, error.read().decode("utf-8")

    def _post(self, fields: dict[str, str]) -> tuple[int, str]:
        request = urllib.request.Request(
            self.url + "pair",
            data=urlencode(fields).encode("utf-8"),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.read().decode("utf-8")
        except HTTPError as error:
            return error.code, error.read().decode("utf-8")

    def test_form_is_served_under_the_token_path(self) -> None:
        status, body = self._get("")
        self.assertEqual(status, 200)
        self.assertIn("Pair this device", body)

    def test_wrong_path_is_404(self) -> None:
        status, _ = self._get("nope")
        self.assertEqual(status, 404)

    def _wait_for_shutdown(self, timeout: float = 5) -> None:
        """The wizard exits on success; its serve_forever loop (the
        one started in setUp) returns by itself."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and self.thread.is_alive():
            time.sleep(0.05)
        self.thread.join(timeout=1)
        self.assertFalse(self.thread.is_alive())

    def test_pairing_link_pairs_and_shuts_down(self) -> None:
        with patch.object(
            cloud_pair_gui, "pair_and_save", return_value="tok123"
        ) as fake_save:
            status, body = self._post(
                {"pairing": "https://cloud.example.com/pair#ABC12345"}
            )
            self.assertEqual(status, 200)
            self.assertIn("Paired", body)
            fake_save.assert_called_once_with(
                self.config_path, "https://cloud.example.com", "ABC12345"
            )
        self._wait_for_shutdown()

    def test_invalid_input_keeps_the_wizard_alive(self) -> None:
        with patch.object(cloud_pair_gui, "pair_and_save") as fake_save:
            status, body = self._post({"pairing": ""})
            self.assertEqual(status, 200)
            self.assertIn("Enter the pairing code", body)
            fake_save.assert_not_called()
        # Still serving: the form is back.
        status, _ = self._get("")
        self.assertEqual(status, 200)

    def test_bare_code_leads_to_the_server_step(self) -> None:
        with patch.object(cloud_pair_gui, "pair_and_save") as fake_save:
            status, body = self._post({"pairing": "ABC12345"})
            self.assertEqual(status, 200)
            self.assertIn("Where is your cloud?", body)
            self.assertIn("Cloud server URL", body)
            # The code is carried along, shown back and hidden.
            self.assertIn("ABC12345", body)
            self.assertIn('name="code" value="ABC12345"', body)
            fake_save.assert_not_called()
        # Still serving: the form is back.
        status, _ = self._get("")
        self.assertEqual(status, 200)

    def test_link_without_a_code_is_rejected_on_the_first_step(self) -> None:
        with patch.object(cloud_pair_gui, "pair_and_save") as fake_save:
            status, body = self._post({"pairing": "https://cloud.example.com/"})
            self.assertEqual(status, 200)
            self.assertIn("No pairing code found", body)
            fake_save.assert_not_called()

    def test_bare_code_then_server_pairs_and_shuts_down(self) -> None:
        with patch.object(
            cloud_pair_gui, "pair_and_save", return_value="tok123"
        ) as fake_save:
            # Step 1: bare code -> server step.
            status, body = self._post({"pairing": "ABC12345"})
            self.assertEqual(status, 200)
            self.assertIn("Where is your cloud?", body)
            # Step 2: server URL + the carried code -> paired.
            status, body = self._post(
                {"code": "ABC12345", "server": "https://cloud.example.com/"}
            )
            self.assertEqual(status, 200)
            self.assertIn("Paired", body)
            fake_save.assert_called_once_with(
                self.config_path, "https://cloud.example.com", "ABC12345"
            )
        self._wait_for_shutdown()

    def test_empty_server_keeps_the_server_step(self) -> None:
        with patch.object(cloud_pair_gui, "pair_and_save") as fake_save:
            status, body = self._post({"code": "ABC12345", "server": ""})
            self.assertEqual(status, 200)
            self.assertIn("Where is your cloud?", body)
            self.assertIn("Enter the cloud server URL", body)
            fake_save.assert_not_called()

    def test_failed_pairing_from_the_server_step_keeps_the_code(self) -> None:
        def boom(config_path: Path, server_url: str, code: str) -> str:
            raise RuntimeError("unknown pairing code")

        with patch.object(cloud_pair_gui, "pair_and_save", side_effect=boom):
            status, body = self._post(
                {"code": "ABC12345", "server": "https://cloud.example.com"}
            )
            self.assertEqual(status, 200)
            # Back on the server step, code still carried.
            self.assertIn("Where is your cloud?", body)
            self.assertIn("Pairing failed", body)
            self.assertIn('name="code" value="ABC12345"', body)


class TestTokenlessWizardHttp(TestWizardHttp):
    """The LAN wizard a headless service runs: no secret path —
    ``http://<pi>:8899`` must be guessable, the one-time pairing code
    is the secret. Every secret-path behaviour must hold at ``/``."""

    TOKEN = ""


class TestRunWizard(unittest.TestCase):
    """run_wizard — the callable the recorder embeds when unpaired."""

    def _free_port(self) -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def test_returns_true_and_pairs_after_a_successful_post(self) -> None:
        with TemporaryDirectory() as tmp:
            config_path = _write_config(Path(tmp))
            port = self._free_port()
            # A fixed wizard token and a fixed port make the URL knowable
            # without scraping stdout.
            with patch.object(
                cloud_pair_gui.secrets, "token_urlsafe", return_value="tok"
            ):
                with patch.object(
                    cloud_pair_gui, "pair_and_save", return_value="tok123"
                ) as fake_save:
                    result: dict[str, bool] = {}
                    thread = threading.Thread(
                        target=lambda: result.__setitem__(
                            "paired",
                            run_wizard(
                                config_path,
                                host="127.0.0.1",
                                port=port,
                                open_browser=False,
                                success_note="Recording starts now.",
                            ),
                        ),
                        daemon=True,
                    )
                    thread.start()
                    url = f"http://127.0.0.1:{port}/tok/"
                    # Wait until the wizard accepts requests.
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        try:
                            with urllib.request.urlopen(url, timeout=1):
                                break
                        except OSError:
                            time.sleep(0.05)
                    else:
                        self.fail("the wizard never came up")
                    request = urllib.request.Request(
                        url + "pair",
                        data=urlencode(
                            {
                                "pairing": (
                                    "https://cloud.example.com/pair#ABC12345"
                                )
                            }
                        ).encode("utf-8"),
                        method="POST",
                    )
                    with urllib.request.urlopen(request, timeout=5) as response:
                        self.assertEqual(response.status, 200)
                        body = response.read().decode("utf-8")
                    self.assertIn("Paired", body)
                    self.assertIn("Recording starts now.", body)
                    thread.join(timeout=5)
            self.assertTrue(result.get("paired"))
            fake_save.assert_called_once_with(
                config_path, "https://cloud.example.com", "ABC12345"
            )

    def test_returns_false_when_no_pairing_happened(self) -> None:
        with TemporaryDirectory() as tmp:
            config_path = _write_config(Path(tmp))

            class FakeServer:
                server_port = 0

                def __init__(self, *args: object) -> None:
                    pass

                def serve_forever(self) -> None:
                    pass  # nobody pairs; the wizard would block forever

                def server_close(self) -> None:
                    pass

            with patch.object(
                cloud_pair_gui, "ThreadingHTTPServer", FakeServer
            ):
                paired = run_wizard(
                    config_path, host="127.0.0.1", open_browser=False
                )
            self.assertFalse(paired)

    def test_url_file_mirrors_the_url_and_is_removed_on_exit(self) -> None:
        """The recorder passes url_file so an unprivileged user can
        read the wizard URL with a plain cat (snap services: reading
        the journal can ask for an admin password)."""
        with TemporaryDirectory() as tmp:
            config_path = _write_config(Path(tmp))
            url_file = Path(tmp) / "pairing-url.txt"
            seen: dict[str, str] = {}

            class FakeServer:
                server_port = 4242

                def __init__(self, *args: object) -> None:
                    pass

                def serve_forever(self) -> None:
                    seen["urls"] = url_file.read_text()

                def server_close(self) -> None:
                    pass

            with patch.object(
                cloud_pair_gui, "ThreadingHTTPServer", FakeServer
            ):
                with patch.object(
                    cloud_pair_gui.secrets, "token_urlsafe", return_value="tok"
                ):
                    paired = run_wizard(
                        config_path,
                        host="127.0.0.1",
                        open_browser=False,
                        url_file=url_file,
                    )
            self.assertFalse(paired)
            self.assertEqual(seen["urls"], "http://127.0.0.1:4242/tok/\n")
            # Gone once the wizard exits: no file means nothing to pair.
            self.assertFalse(url_file.exists())

    def test_network_wizard_url_has_no_secret_path(self) -> None:
        """The headless service: http://<device>:8899/ — predictable
        address, one-time pairing code as the only secret."""
        with TemporaryDirectory() as tmp:
            config_path = _write_config(Path(tmp))
            url_file = Path(tmp) / "pairing-url.txt"
            seen: dict[str, str] = {}

            class FakeServer:
                server_port = 8899

                def __init__(self, *args: object) -> None:
                    pass

                def serve_forever(self) -> None:
                    seen["urls"] = url_file.read_text()

                def server_close(self) -> None:
                    pass

            with patch.object(
                cloud_pair_gui, "ThreadingHTTPServer", FakeServer
            ):
                run_wizard(
                    config_path, host="0.0.0.0", open_browser=False,
                    url_file=url_file,
                )
            first = seen["urls"].splitlines()[0]
            self.assertEqual(
                first, f"http://127.0.0.1:{cloud_pair_gui.WIZARD_LAN_PORT}/"
            )

    def test_busy_port_falls_back_to_a_random_one(self) -> None:
        with TemporaryDirectory() as tmp:
            config_path = _write_config(Path(tmp))
            binds: list[int] = []

            class FakeServer:
                server_port = 4567

                def __init__(self, addr: tuple, handler: object) -> None:
                    binds.append(addr[1])
                    if addr[1] != 0:
                        raise OSError("address in use")

                def serve_forever(self) -> None:
                    pass

                def server_close(self) -> None:
                    pass

            with patch.object(
                cloud_pair_gui, "ThreadingHTTPServer", FakeServer
            ):
                paired = run_wizard(
                    config_path, host="127.0.0.1", port=8899,
                    open_browser=False,
                )
            self.assertFalse(paired)
            self.assertEqual(binds, [8899, 0])


class TestSnapMenuLaunch(unittest.TestCase):
    """main() under the snap: the applications-menu entry must open
    the service's wizard (or the dashboard once paired) — no config
    in the CWD of a menu launch, no terminal."""

    def test_opens_the_service_wizard_url(self) -> None:
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "pairing-url.txt").write_text(
                "http://127.0.0.1:4242/tok/\nhttp://192.168.1.5:4242/tok/\n"
            )
            with patch.dict(
                os.environ, {"SNAP_NAME": "bark-monitor", "SNAP_COMMON": str(base)}
            ):
                with patch.object(cloud_pair_gui.webbrowser, "open") as browser:
                    cloud_pair_gui.main()
            # First line: localhost, the machine the menu was clicked on.
            browser.assert_called_once_with("http://127.0.0.1:4242/tok/")

    def test_opens_the_dashboard_when_already_paired(self) -> None:
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path = _write_config(base)
            saved = Parameters.read(config_path)
            saved.cloud_parameters = CloudParameters(
                server_url="https://cloud.example.com", device_token="tok123"
            )
            saved.save(config_path)
            with patch.dict(
                os.environ, {"SNAP_NAME": "bark-monitor", "SNAP_COMMON": str(base)}
            ):
                with patch.object(cloud_pair_gui.webbrowser, "open") as browser:
                    cloud_pair_gui.main()
            browser.assert_called_once_with("https://cloud.example.com")

    def test_reports_when_the_service_reports_nothing(self) -> None:
        with TemporaryDirectory() as tmp:
            with patch.dict(
                os.environ, {"SNAP_NAME": "bark-monitor", "SNAP_COMMON": tmp}
            ):
                with patch.object(cloud_pair_gui, "SERVICE_WAIT_SECONDS", 0.0):
                    with patch.object(cloud_pair_gui.logger, "error") as error:
                        cloud_pair_gui.main()
            error.assert_called_once()


class TestPairWithCloudSurfacesServerMessages(unittest.TestCase):
    """The server answers pairing failures with a {"detail": ...}
    message (unknown code, already-paired uid, ...); the wizard can
    only show what the exception carries, so pair_with_cloud must
    surface the detail rather than requests' bare
    "409 Client Error: Conflict for url: ..."."""

    def test_detail_becomes_the_error_message(self) -> None:
        class FakeResponse:
            ok = False
            status_code = 409

            def json(self) -> dict:
                return {"detail": "This device is already paired as 'Living room'."}

        with patch.object(
            bark_cloud_sync.requests, "post", return_value=FakeResponse()
        ):
            with self.assertRaises(RuntimeError) as ctx:
                bark_cloud_sync.pair_with_cloud(
                    "https://cloud.example.com", "ABC12345", "uid-1"
                )
        self.assertIn("already paired as 'Living room'", str(ctx.exception))

    def test_body_without_detail_falls_back_to_raise_for_status(self) -> None:
        class FakeResponse:
            ok = False
            status_code = 500

            def json(self) -> dict:
                raise ValueError("not json")

            def raise_for_status(self) -> None:
                raise requests.HTTPError("500 Server Error")

        with patch.object(
            bark_cloud_sync.requests, "post", return_value=FakeResponse()
        ):
            with self.assertRaises(requests.HTTPError):
                bark_cloud_sync.pair_with_cloud(
                    "https://cloud.example.com", "ABC12345", "uid-1"
                )


class TestRunPairedServer(unittest.TestCase):
    """run_paired_server — the status page the recorder serves while
    recording, with the Unpair button that re-enters the wizard."""

    def _free_port(self) -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def test_page_shows_server_and_unpair_button(self) -> None:
        port = self._free_port()
        with patch.object(
            cloud_pair_gui.secrets, "token_urlsafe", return_value="tok"
        ):
            server = cloud_pair_gui.run_paired_server(
                "https://cloud.example.com",
                lambda: None,
                host="127.0.0.1",
                port=port,
            )
        try:
            self.assertIsNotNone(server)
            url = f"http://127.0.0.1:{port}/tok/"
            with urllib.request.urlopen(url, timeout=5) as response:
                self.assertEqual(response.status, 200)
                body = response.read().decode("utf-8")
            self.assertIn("This device is paired", body)
            self.assertIn("https://cloud.example.com", body)
            self.assertIn("Unpair this device", body)
        finally:
            server.shutdown()
            server.server_close()

    def test_unpair_button_calls_the_callback_once(self) -> None:
        port = self._free_port()
        calls: list[str] = []
        with patch.object(
            cloud_pair_gui.secrets, "token_urlsafe", return_value="tok"
        ):
            server = cloud_pair_gui.run_paired_server(
                None,
                lambda: calls.append("unpaired"),
                host="127.0.0.1",
                port=port,
            )
        try:
            self.assertIsNotNone(server)
            base = f"http://127.0.0.1:{port}/tok"
            with urllib.request.urlopen(
                urllib.request.Request(f"{base}/unpair", method="POST"),
                timeout=5,
            ) as response:
                self.assertEqual(response.status, 200)
                body = response.read().decode("utf-8")
            self.assertIn("Unpaired", body)
            # The handler runs the callback right after responding: the
            # response can beat it across threads, so wait, not assert.
            deadline = time.monotonic() + 5
            while not calls and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(calls, ["unpaired"])
            # A second POST is refused: unpairing is a one-shot.
            with self.assertRaises(HTTPError) as ctx:
                urllib.request.urlopen(
                    urllib.request.Request(f"{base}/unpair", method="POST"),
                    timeout=5,
                )
            self.assertEqual(ctx.exception.code, 404)
        finally:
            server.shutdown()
            server.server_close()

    def test_taken_port_returns_none(self) -> None:
        port = self._free_port()
        with socket.socket() as blocker:
            blocker.bind(("127.0.0.1", port))
            blocker.listen(1)
            server = cloud_pair_gui.run_paired_server(
                "https://cloud.example.com",
                lambda: None,
                host="127.0.0.1",
                port=port,
            )
        self.assertIsNone(server)


class _FakeSnapctl:
    """``snapctl is-connected`` stand-in: connected plugs listed in
    ``connected``."""

    def __init__(self, connected: list[str]) -> None:
        self.connected = connected
        self.calls: list[str] = []

    def __call__(self, command, **kwargs):
        plug = command[2]
        self.calls.append(plug)
        code = 0 if plug in self.connected else 1
        return subprocess.CompletedProcess(command, code, b"", b"")


class TestAudioPlugStatus(unittest.TestCase):
    """The wizard warns about disconnected snap audio interfaces —
    neither ``alsa`` nor ``audio-record`` auto-connects, and without
    them the recording service finds no microphone."""

    def test_not_under_snap_reports_nothing(self) -> None:
        # pip install / docker / a dev venv: no snapctl to consult.
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(cloud_pair_gui.disconnected_audio_plugs(), [])
            self.assertIsNone(cloud_pair_gui.audio_access_warning())
            self.assertNotIn("Microphone", cloud_pair_gui.form_page("/").decode())

    def test_connected_plugs_report_nothing(self) -> None:
        snapctl = _FakeSnapctl(connected=list(cloud_pair_gui.AUDIO_PLUGS))
        with (
            patch.dict(os.environ, {"SNAP_NAME": "bark-monitor"}),
            patch.object(cloud_pair_gui, "run", snapctl),
        ):
            self.assertEqual(cloud_pair_gui.disconnected_audio_plugs(), [])
            self.assertIsNone(cloud_pair_gui.audio_access_warning())

    def test_disconnected_plug_warns_with_the_command(self) -> None:
        snapctl = _FakeSnapctl(connected=["audio-record"])
        with (
            patch.dict(os.environ, {"SNAP_NAME": "bark-monitor"}),
            patch.object(cloud_pair_gui, "run", snapctl),
        ):
            self.assertEqual(cloud_pair_gui.disconnected_audio_plugs(), ["alsa"])
            warning = cloud_pair_gui.audio_access_warning()
            self.assertIn("sudo snap connect bark-monitor:alsa", warning)
            self.assertIn(
                "snap restart bark-monitor.bark-monitor-cloud-record", warning
            )

    def test_wizard_page_shows_the_connect_command(self) -> None:
        snapctl = _FakeSnapctl(connected=[])
        with (
            patch.dict(os.environ, {"SNAP_NAME": "bark-monitor"}),
            patch.object(cloud_pair_gui, "run", snapctl),
        ):
            html = cloud_pair_gui.form_page("/").decode()
        self.assertIn("Microphone access is not enabled yet", html)
        self.assertIn("snap connect bark-monitor:alsa", html)
        self.assertIn("snap connect bark-monitor:audio-record", html)


if __name__ == "__main__":
    unittest.main()
