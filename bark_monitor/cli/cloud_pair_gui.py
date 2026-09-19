"""GUI pairing wizard for the hosted bark_monitor cloud.

A zero-flag alternative to ``bark-monitor-cloud-pair``: instead of a
terminal command with three flags, the user gets a form in their
browser. The dashboard shows an 8-character pairing code (or a full
``https://cloud.example.com/pair#CODE`` link); the user pastes it in
the wizard and the token lands in the config file, exactly as the CLI
would write it (both share ``pair_and_save``).

Stdlib only — ``http.server`` bound to localhost by default, served
under a one-time random URL path (like a Jupyter token) so nothing
else on the machine can drive the pairing. On success the wizard
serves a confirmation page and exits.

Headless machines (a Pi over SSH): pass ``--host`` to expose the
wizard on the network, or keep localhost and reach it through an SSH
tunnel — the URL is printed to the terminal either way.
"""

import secrets
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import tyro

from bark_monitor import logger
from bark_monitor.cli.cloud_pair import pair_and_save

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
<p class="fine">The code works once and expires in 60 minutes.</p>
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


def success_page() -> bytes:
    return _page("""
<h1>Paired</h1>
<div class="card">
  <p class="ok">This device is now paired with the bark_monitor cloud
  and its token is saved in the config file.</p>
  <p>Start (or restart) the recorder with
  <code>bark-monitor-cloud-record</code> and events will mirror to the
  dashboard. You can close this page.</p>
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

    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path
        self.token = secrets.token_urlsafe(16)
        self.server: ThreadingHTTPServer | None = None


def make_handler(state: _WizardState) -> type[BaseHTTPRequestHandler]:
    class WizardHandler(BaseHTTPRequestHandler):
        def _send(self, body: bytes, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _is_wizard_path(self, suffix: str = "") -> bool:
            return self.path == f"/{state.token}{suffix}" or self.path == (
                f"/{state.token}{suffix}/"
            )

        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            if self._is_wizard_path():
                self._send(form_page(f"/{state.token}/pair"))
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
                self._send(
                    on_error(
                        f"Pairing failed: {error}. Check the code and try"
                        " again (it may have expired)."
                    )
                )
                return
            self._send(success_page())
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
            action = f"/{state.token}/pair"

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
                            f"/{state.token}/",
                            "Enter the cloud server URL.",
                        )
                    )
                    return
                self._pair(
                    server_url.rstrip("/"),
                    code,
                    lambda error: server_page(action, code, f"/{state.token}/", error),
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
            self._send(server_page(action, pairing.strip(), f"/{state.token}/"))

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
    from the network — fine on a home LAN, avoid on shared networks."""
    port: int = 0
    """0 picks a free port automatically."""
    no_browser: bool = False
    """Do not open the browser; print the URL instead (headless setups)."""


def main() -> None:
    parameters = tyro.cli(WizardParameters)
    if not parameters.config_file.exists():
        logger.error(
            f"Config file {parameters.config_file} not found — pass"
            " --config-file with the path your recorder uses"
            " (see the record documentation)."
        )
        return
    state = _WizardState(Path(parameters.config_file))
    httpd = ThreadingHTTPServer((parameters.host, parameters.port), make_handler(state))
    state.server = httpd
    if parameters.host == "localhost":
        display_host = "127.0.0.1"
    else:
        display_host = parameters.host
    url = f"http://{display_host}:{httpd.server_port}/{state.token}/"
    # The logger has no handler configured on the device: the URL is
    # the wizard's lifeline, print it unconditionally (flushed: a
    # piped/redirected stdout is block-buffered otherwise).
    print(f"Pairing wizard: {url}", flush=True)
    if not parameters.no_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
