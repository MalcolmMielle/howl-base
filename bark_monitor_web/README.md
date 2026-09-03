# bark_monitor_web

The local web app for the bark monitor: a small Flutter UI (phone- and
desktop-shaped) that talks to the local web service
(`bark_monitor.cli.web_service`) running on the same machine.

## What it does

* Shows the activities as they are detected (barks, other sounds).
* Starts/stops the recording remotely (`/start`, `/stop`).
* Reads the daily barking total.

## Running

Start the web service on the machine doing the recording
(`python bark_monitor/cli/web_service/main.py`); then run the app:

```bash
flutter run -d web-server
```

By default the app talks to `http://127.0.0.1:8000/` — the Flutter
widget in `lib/main.dart` has the URL if you need to change it.

## Authentication

If the web service is bound to anything other than `127.0.0.1` /
`localhost`, it requires every request to carry an `X-Bark-Token`
header with the token from the service's parameters file
(`server_token`, auto-generated on first start). The current app is
built for the localhost use case; sending the header is not wired in
yet — when pointing it at a remote service, send
`X-Bark-Token: <token>` with every request.
