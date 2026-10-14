"""GUI pairing wizard for the hosted bark_monitor cloud.

A zero-flag alternative to ``bark-monitor-cloud-pair``: instead of a
terminal command with three flags, the user gets a form in their
browser. The dashboard shows an 8-character pairing code (or a full
``https://cloud.example.com/pair#CODE`` link); the user pastes it in
the wizard and the token lands in the config file, exactly as the CLI
would write it (both share ``pair_and_save``).

Stdlib only — ``http.server`` bound to localhost by default, served
under a one-time random URL path (like a Jupyter token) so nothing
else on the machine can drive the pairing. Network-bound wizards
(headless service mode) serve a plain ``/`` on a fixed port instead:
the address must be predictable and the one-time pairing code is the
secret. On success the wizard serves a confirmation page and exits.

Besides the standalone command, the recorder itself starts the wizard
in-process when it finds no pairing (see
``bark_monitor.cli.cloud_record``): under the snap daemon or docker
the wizard is the setup UI — its URL lands in the logs and in a
plain ``pairing-url.txt`` next to the config (readable without the
admin password a snap service's journal can demand), the user
opens it from any browser on the network, and recording starts as
soon as the pair succeeds.

Under the snap, the wizard even has an applications-menu entry
(*Bark Monitor — Pair with cloud*): launched from the menu, the
command reads the service's state and opens the wizard — or the
dashboard, once paired — in the system browser, so a non-technical
user never touches a terminal (``_open_service_wizard_or_dashboard``).

Headless machines (a Pi): the service wizard binds the network on a
fixed port — ``http://<pi>:8899`` from any browser on the same
network, no SSH involved. The exact URL is printed to the terminal
either way (``--host`` exposes a standalone run the same way).
"""

import os
import secrets
import socket
import threading
import time
import webbrowser
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from subprocess import run
from urllib.parse import parse_qs, urlsplit

import tyro

from bark_monitor import logger
from bark_monitor.cli.cloud_pair import pair_and_save
from bark_monitor.cli.get_param import Parameters

STYLE = """
body { font-family: system-ui, sans-serif; background: #f6f5ee;
       color: #24292f; max-width: 34rem; margin: 4rem auto; padding: 0 1rem; }
h1 { font-size: 1.4rem; }
code { background: #e9e8dd; padding: 0.1rem 0.4rem; border-radius: 4px; }
.card { background: #fff; border: 1px solid #ddd9c3; border-radius: 8px;
        padding: 1.5rem; }
label { display: block; margin: 1rem 0 0.25rem; font-weight: 600; }
input[type=text] { width: 100%; box-sizing: border-box; padding: 0.5rem;
                   border: 1px solid #ccc; border-radius: 6px;
                   font-size: 1rem; }
button { margin-top: 1.25rem; padding: 0.5rem 1.25rem; font-size: 1rem;
         border: 0; border-radius: 6px; background: #3d3b36; color: #fff;
         cursor: pointer; }
.fine { color: #6e6a60; font-size: 0.85rem; }
.error { color: #b3261e; }
.ok { color: #1b5e20; font-weight: 600; }
"""


AUDIO_PLUGS = ("alsa", "audio-record")
"""Snap plugs the recording service needs: ``alsa`` for the raw devices
(the daemon records without a session sound server), ``audio-record``
for the audio interfaces. Neither auto-connects — the store must grant
auto-connection, or the user connects them by hand."""


def disconnected_audio_plugs() -> list[str]:
    """Names of the snap audio plugs that are not connected.

    Empty when not under snap (pip, docker, a dev venv) or when every
    plug answers connected. ``snapctl is-connected`` exits nonzero for
    a disconnected plug; it only exists inside a snap run, guarded by
    ``SNAP_NAME``.
    """
    if "SNAP_NAME" not in os.environ:
        return []
    missing = []
    for plug in AUDIO_PLUGS:
        result = run(
            ["snapctl", "is-connected", plug], capture_output=True
        )
        if result.returncode != 0:
            missing.append(plug)
    return missing


def audio_access_warning() -> str | None:
    """A human-readable warning line for the service logs, or None."""
    missing = disconnected_audio_plugs()
    if not missing:
        return None
    snap = os.environ.get("SNAP_NAME", "bark-monitor")
    commands = " ".join(f"sudo snap connect {snap}:{plug}" for plug in missing)
    return (
        "The microphone is not accessible yet: connect the audio "
        f"interfaces on this device with `{commands}`, then restart the "
        f"service (`sudo snap restart {snap}.bark-monitor-cloud-record`)."
    )


def _audio_access_html() -> str:
    """The wizard-page block telling the user to connect the plugs."""
    missing = disconnected_audio_plugs()
    if not missing:
        return ""
    snap = os.environ.get("SNAP_NAME", "bark-monitor")
    lines = "".join(
        f"<code>snap connect {snap}:{escape(plug)}</code><br>" for plug in missing
    )
    restart = f"<code>snap restart {snap}.bark-monitor-cloud-record</code>"
    return f"""
<div class="card" style="margin-top:1rem; border-color:#b3261e;">
  <p class='error'><strong>Microphone access is not enabled yet.</strong>
  Until it is, recording cannot find the microphone. Run, on this
  device (SSH or a terminal):</p>
  <p>sudo {lines}</p>
  <p class='fine'>Then <b>sudo {restart}</b> — recording starts by
  itself, no other setup needed.</p>
</div>
"""


def _page(body: str) -> bytes:
    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<title>Pair with the bark_monitor cloud</title>"
        f"<style>{STYLE}</style></head><body>{body}</body></html>"
    )
    return html.encode("utf-8")


def form_page(action: str, error: str | None = None) -> bytes:
    error_html = f"<p class='error'>{error}</p>" if error else ""
    body = f"""
<h1>Pair this device with the cloud</h1>
<div class="card">
  <form method="post" action="{action}">
    <label for="pairing">Pairing code or link</label>
    <input type="text" id="pairing" name="pairing" autofocus
           placeholder="ABC23456 — or paste the link from the dashboard" required>
    <p class="fine">The dashboard shows the code (or a
      <code>/pair#CODE</code> link) when you create the device. A link
      pairs right away; a bare code asks for the cloud address next.</p>
    {error_html}
    <button type="submit">Next</button>
  </form>
</div>
{_audio_access_html()}<p class="fine">The code works once and expires in 60 minutes.</p>
"""
    return _page(body)


def server_page(
    action: str, code: str, back_url: str, error: str | None = None
) -> bytes:
    """Second step, reached only with a bare code: ask for the server."""
    error_html = f"<p class='error'>{error}</p>" if error else ""
    body = f"""
<h1>Where is your cloud?</h1>
<div class="card">
  <form method="post" action="{action}">
    <input type="hidden" name="code" value="{escape(code)}">
    <label for="server">Cloud server URL</label>
    <input type="text" id="server" name="server" autofocus
           placeholder="https://cloud.example.com" required>
    <p class="fine">Where your dashboard runs.</p>
    {error_html}
    <button type="submit">Pair</button>
  </form>
  <p class="fine">Pasting a pairing link instead?
    <a href="{back_url}">Start over</a></p>
</div>
<p class="fine">Pairing code <code>{escape(code)}</code> — works once,
expires in 60 minutes.</p>
"""
    return _page(body)


def success_page(note: str) -> bytes:
    return _page(f"""
<h1>Paired</h1>
<div class="card">
  <p class="ok">This device is now paired with the bark_monitor cloud
  and its token is saved in the config file.</p>
  <p>{note}</p>
</div>
""")


def parse_pairing_input(
    pairing: str, server: str | None = None
) -> tuple[str, str] | None:
    """Extract (server_url, pairing_code) from the user's paste.

    Accepts either a bare 8-character code (the server URL must then
    come from the ``server`` field) or a full pairing link
    ``https://cloud.example.com/pair#CODE`` — the link carries both.
    Returns None when neither yields a server URL and a code.
    """
    pairing = pairing.strip()
    if pairing == "":
        return None
    if "://" in pairing:
        split = urlsplit(pairing)
        server_url = f"{split.scheme}://{split.netloc}"
        # The code lives in the fragment (#CODE or #code=CODE), with
        # the last path segment as a fallback (?code= or /pair/CODE).
        code = split.fragment
        if code.startswith("code="):
            code = code[len("code=") :]
        if code == "":
            query = parse_qs(split.query)
            code = (query.get("code") or [""])[0]
        if code == "" and split.path != "":
            code = split.path.rstrip("/").rsplit("/", maxsplit=1)[-1]
        code = code.strip()
        if code == "":
            return None
        return server_url, code
    if server is None or server.strip() == "":
        return None
    return server.strip().rstrip("/"), pairing


class _WizardState:
    """Mutable state shared by the handler threads."""

    def __init__(self, config_path: Path, token: str | None = None) -> None:
        self.config_path = config_path
        # One-time random URL path (like a Jupyter token) unless the
        # wizard is exposed on the network, where a predictable path
        # is the point (run_wizard decides).
        self.token = token if token is not None else secrets.token_urlsafe(16)
        self.server: ThreadingHTTPServer | None = None
        # Flipped when a pair succeeds: run_wizard reports it to its caller.
        self.paired = False
        # Shown on the success page; the in-recorder wizard overrides it
        # with "recording starts now".
        self.success_note = (
            "Start (or restart) the recorder with"
            " <code>bark-monitor-cloud-record</code> and events will"
            " mirror to the dashboard. You can close this page."
        )

    @property
    def base_path(self) -> str:
        """Wizard root: ``/<token>`` with a secret path, ``/`` on the
        network (where the pairing code is the secret, not the path)."""
        return f"/{self.token}" if self.token else ""


def make_handler(state: _WizardState) -> type[BaseHTTPRequestHandler]:
    class WizardHandler(BaseHTTPRequestHandler):
        def _send(self, body: bytes, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _is_wizard_path(self, suffix: str = "") -> bool:
            base = state.base_path
            return self.path == f"{base}{suffix}" or self.path == (
                f"{base}{suffix}/"
            )

        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            if self._is_wizard_path():
                self._send(form_page(f"{state.base_path}/pair"))
            else:
                self._send(_page("<h1>Not found</h1>"), status=404)

        def _pair(
            self,
            server_url: str,
            code: str,
            on_error: "Callable[[str], bytes]",
        ) -> None:
            """Attempt the pairing; success ends the wizard, failure
            re-renders the step the user came from (``on_error``)."""
            try:
                pair_and_save(state.config_path, server_url, code)
            except Exception as error:  # noqa: BLE001 (shown to the user)
                logger.warning(f"cloud pairing failed: {error}")
                # Throttle: on a network-reachable wizard the one-time
                # code is the only secret — keep brute force hopeless.
                time.sleep(1)
                self._send(
                    on_error(
                        f"Pairing failed: {error}. Check the code and try"
                        " again (it may have expired)."
                    )
                )
                return
            self._send(success_page(state.success_note))
            state.paired = True
            # Shutdown from a helper thread: shutdown() blocks until
            # the serve_forever loop in the main thread notices it.
            server = state.server
            if server is not None:
                threading.Thread(target=server.shutdown, daemon=True).start()

        def do_POST(self) -> None:  # noqa: N802 (http.server API)
            if not self._is_wizard_path("/pair"):
                self._send(_page("<h1>Not found</h1>"), status=404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            fields = parse_qs(self.rfile.read(length).decode("utf-8"))
            action = f"{state.base_path}/pair"
            back = f"{state.base_path}/"

            # Step 2 submission: a bare code carried in a hidden
            # field, now paired with the server URL the user entered.
            code = (fields.get("code") or [""])[0].strip()
            if code != "":
                server_url = (fields.get("server") or [""])[0].strip()
                if server_url == "":
                    self._send(
                        server_page(
                            action,
                            code,
                            back,
                            "Enter the cloud server URL.",
                        )
                    )
                    return
                self._pair(
                    server_url.rstrip("/"),
                    code,
                    lambda error: server_page(action, code, back, error),
                )
                return

            # Step 1 submission: a bare code asks for the server next;
            # a pairing link carries the server and pairs right away.
            pairing = (fields.get("pairing") or [""])[0]
            parsed = parse_pairing_input(pairing)
            if parsed is not None:
                server_url, code = parsed
                self._pair(
                    server_url,
                    code,
                    lambda error: form_page(action, error),
                )
                return
            if pairing.strip() == "":
                self._send(
                    form_page(
                        action,
                        "Enter the pairing code or paste the pairing link.",
                    )
                )
                return
            if "://" in pairing:
                # A URL without any code in it: send the user back to
                # step 1 rather than treating the URL as a code.
                self._send(form_page(action, "No pairing code found in that link."))
                return
            # A bare code: move on to the server step, which also
            # shows it back for a sanity check.
            self._send(server_page(action, pairing.strip(), back))

        def log_message(self, format: str, *args: object) -> None:
            # Quieter terminals: pairing is a one-shot interaction.
            logger.info("pairing wizard: " + (format % args))

    return WizardHandler


@dataclass(kw_only=True)
class WizardParameters:
    config_file: Path = Path("parameters.json")
    """Config file the device token is written to."""
    host: str = "127.0.0.1"
    """Bind the wizard to this host; anything but localhost is reachable
    from the network — fine on a home LAN, avoid on shared networks.
    A non-local bind also drops the secret path: the wizard serves a
    plain `/` and the one-time pairing code is the secret."""
    port: int = 0
    """0 picks a free port automatically."""
    no_browser: bool = False
    """Do not open the browser; print the URL instead (headless setups)."""


def _lan_ip() -> str | None:
    """This machine's address on the LAN, best-effort.

    A UDP connect sends no traffic — it only makes the OS pick a route
    and report the local endpoint. The remote address is TEST-NET-1,
    chosen precisely because it is never routed.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))
            return sock.getsockname()[0]
    except OSError:
        return None


WIZARD_LAN_PORT = 8899
"""The fixed port the network-facing wizard binds in service mode, so
a headless device has a predictable address — ``http://<device>:8899``
from any browser on the network. If the port is taken a random one is
used; the actual URL still lands in the logs and in
``pairing-url.txt``."""


def run_wizard(
    config_path: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    open_browser: bool = True,
    success_note: str | None = None,
    url_file: Path | None = None,
    secret_path: bool | None = None,
) -> bool:
    """Serve the wizard until pairing succeeds, or the user gives up.

    Returns True when the device was paired and the token saved. The
    recorder calls this in-process when it finds no pairing: the wizard
    runs inside it (snap daemon, docker), so pairing is not a second
    command the user has to remember.

    With ``host="0.0.0.0"`` the URL is printed for localhost and for
    the machine's LAN address — on a headless box that line in the
    logs is the user's entry point.

    ``url_file`` mirrors the URL(s) into a plain file for unprivileged
    readers: reading a snap service's journal can ask for an admin
    password (polkit), a file next to the config never does. The
    file is removed when the wizard exits, paired or not.

    ``secret_path`` picks the URL shape: a one-time random path (like
    a Jupyter token, the default on localhost) or a plain ``/``. On
    a network-bound wizard (the headless service) ``/`` is the point:
    the address must be guessable — ``http://pi:8899`` — and the
    one-time pairing code is the secret. ``None`` decides by host.
    A busy ``port`` falls back to a random one.
    """
    if secret_path is None:
        secret_path = host in ("127.0.0.1", "localhost", "::1")
    state = _WizardState(
        Path(config_path), token=secrets.token_urlsafe(16) if secret_path else ""
    )
    if success_note is not None:
        state.success_note = success_note
    try:
        httpd = ThreadingHTTPServer((host, port), make_handler(state))
    except OSError:
        if port == 0:
            raise
        logger.warning(
            f"port {port} is taken — the wizard uses a random one"
            " (its address lands in the logs and pairing-url.txt)"
        )
        httpd = ThreadingHTTPServer((host, 0), make_handler(state))
    state.server = httpd
    display_host = "127.0.0.1" if host in ("localhost", "0.0.0.0", "::") else host
    path = f"/{state.token}/" if state.token else "/"
    urls = [f"http://{display_host}:{httpd.server_port}{path}"]
    if host in ("0.0.0.0", "::"):
        lan = _lan_ip()
        if lan is not None:
            urls.append(f"http://{lan}:{httpd.server_port}{path}")
    # The logger has no handler configured on the device: the URL is
    # the wizard's lifeline, print it unconditionally (flushed: a
    # piped/redirected stdout is block-buffered otherwise).
    for url in urls:
        print(f"Pairing wizard: {url}", flush=True)
    if url_file is not None:
        try:
            url_file.write_text("".join(f"{url}\n" for url in urls))
        except OSError as error:
            logger.warning(
                f"could not write the wizard URL to {url_file}: {error}"
            )
    if open_browser:
        webbrowser.open(urls[0])
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        if url_file is not None:
            with suppress(OSError):
                url_file.unlink(missing_ok=True)
    return state.paired


def paired_page(server_url: str | None, action: str) -> bytes:
    """Status page served while the recorder runs: paired, with Unpair."""
    server_html = (
        f" Cloud: <code>{escape(server_url)}</code>." if server_url else ""
    )
    body = f"""
<h1>This device is paired</h1>
<div class="card">
  <p class="ok">Recording to the cloud{server_html}</p>
  <form method="post" action="{action}">
    <p class="fine">Unpairing drops the saved device token and stops
      recording; the pairing wizard starts again on this port.</p>
    <button type="submit">Unpair this device</button>
  </form>
</div>
"""
    return _page(body)


def unpaired_page() -> bytes:
    return _page("""
<h1>Unpaired</h1>
<div class="card">
  <p class="ok">The device token is dropped and recording has stopped.</p>
  <p>The pairing wizard takes over this port — reload in a moment.</p>
</div>
""")


def run_paired_server(
    server_url: str | None,
    on_unpair: Callable[[], None],
    *,
    host: str = "0.0.0.0",
    port: int = WIZARD_LAN_PORT,
) -> ThreadingHTTPServer | None:
    """Serve a paired-status page with an Unpair button, in the background.

    The wizard's address stays this device's one predictable URL: while
    the recorder runs, ``http://<device>:8899`` answers "paired" instead
    of nothing, and its button re-enters the wizard without a terminal
    or a dashboard round-trip (a headless device can be re-sold or moved
    between accounts entirely on the LAN). ``on_unpair`` runs once, in
    the handler thread, after the confirmation page is sent.

    Returns the server — the recorder owns its lifetime (``shutdown()``
    then ``server_close()`` so the wizard can take the port back), or
    ``None`` when the port cannot be bound: the page is a convenience,
    recording must not die for it. The URL shape follows the wizard's
    (secret path on localhost, plain ``/`` on the network) with the
    same LAN trust model: anyone who can reach the port could pair
    anyway.
    """
    secret_path = host in ("127.0.0.1", "localhost", "::1")
    token = secrets.token_urlsafe(16) if secret_path else ""
    base = f"/{token}" if token else ""
    # One-shot guard: the Unpair button must not fire twice between the
    # click and the recorder taking the page down.
    unpaired = {"done": False}

    class PairedHandler(BaseHTTPRequestHandler):
        def _send(self, body: bytes, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _is(self, suffix: str = "") -> bool:
            return self.path in (f"{base}{suffix}", f"{base}{suffix}/")

        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            if self._is():
                self._send(paired_page(server_url, f"{base}/unpair"))
            else:
                self._send(_page("<h1>Not found</h1>"), status=404)

        def do_POST(self) -> None:  # noqa: N802 (http.server API)
            if not self._is("/unpair") or unpaired["done"]:
                self._send(_page("<h1>Not found</h1>"), status=404)
                return
            unpaired["done"] = True
            self._send(unpaired_page())
            # No self-shutdown here: the recorder owns this server's
            # lifetime (it must server_close before the wizard can
            # take the port back); the flag above makes the button a
            # one-shot until then.
            on_unpair()

        def log_message(self, format: str, *args: object) -> None:
            logger.info("paired page: " + (format % args))

    try:
        httpd = ThreadingHTTPServer((host, port), PairedHandler)
    except OSError as error:
        logger.warning(
            f"could not bind {host}:{port} for the paired page: {error}"
            " — unpairing stays possible from the dashboard."
        )
        return None
    display_host = "127.0.0.1" if host in ("localhost", "0.0.0.0", "::") else host
    path = f"/{token}/" if token else "/"
    urls = [f"http://{display_host}:{httpd.server_port}{path}"]
    if host in ("0.0.0.0", "::"):
        lan = _lan_ip()
        if lan is not None:
            urls.append(f"http://{lan}:{httpd.server_port}{path}")
    for url in urls:
        print(f"Paired status page: {url}", flush=True)
    threading.Thread(
        target=httpd.serve_forever, name="paired-page", daemon=True
    ).start()
    return httpd


SERVICE_WAIT_SECONDS = 15.0
"""How long the snap menu launcher waits for the recorder service to
report a wizard or a pairing (a click can race the service start)."""


def _open(url: str) -> None:
    """Hand a URL to the system browser; fall back to printing it."""
    if not webbrowser.open(url):
        print(url, flush=True)


def _snap_service_state() -> tuple[Path, Path] | None:
    """Wizard-URL file and config of the always-on recorder service.

    All apps of a snap share the same ``$SNAP_COMMON`` — the recorder's
    revision-independent data dir, where its config and the wizard's
    URL file live — so a menu-launched command can read what the
    service wrote: no privileges and no terminal involved. Gated on the
    snap's own name: a process inside another snap has a
    ``SNAP_COMMON`` too, but it belongs to that snap.
    """
    if os.environ.get("SNAP_NAME") != "bark-monitor":
        return None
    data = os.environ.get("SNAP_COMMON")
    if not data:
        return None
    base = Path(data)
    return base / "pairing-url.txt", base / "parameters.json"


def _open_service_wizard_or_dashboard(url_file: Path, config: Path) -> None:
    """Snap menu flow: hand the user's browser the service's wizard.

    The always-on ``bark-monitor-cloud-record`` service is either
    waiting in its pairing wizard (URL in ``url_file``) or already
    paired (a device token in the service config — then open its
    dashboard instead). Never a second wizard: the service's one is
    the entry point that lets recording start by itself, and a
    menu-launched process has no config file in its CWD anyway.
    """
    deadline = time.monotonic() + SERVICE_WAIT_SECONDS
    while time.monotonic() < deadline:
        if url_file.exists():
            urls = url_file.read_text().split()
            if urls:
                _open(urls[0])
                return
        try:
            saved = Parameters.read(config)
        except Exception:  # noqa: BLE001 (no config yet: service is young)
            saved = None
        if saved is not None:
            cloud = saved.cloud_parameters
            if cloud is not None and cloud.device_token is not None:
                if cloud.server_url:
                    _open(cloud.server_url)
                return
        time.sleep(0.25)
    logger.error(
        "The bark-monitor-cloud-record service reports neither a"
        " pairing wizard nor a pairing — is it running? Check with"
        " `snap services bark-monitor`."
    )


def main() -> None:
    # Launched from the applications menu (snap): reuse the always-on
    # service's state instead of pairing over a CWD config.
    service = _snap_service_state()
    if service is not None:
        _open_service_wizard_or_dashboard(*service)
        return
    parameters = tyro.cli(WizardParameters)
    if not parameters.config_file.exists():
        logger.error(
            f"Config file {parameters.config_file} not found — pass"
            " --config-file with the path your recorder uses"
            " (see the record documentation)."
        )
        return
    run_wizard(
        Path(parameters.config_file),
        host=parameters.host,
        port=parameters.port,
        open_browser=not parameters.no_browser,
    )


if __name__ == "__main__":
    main()
