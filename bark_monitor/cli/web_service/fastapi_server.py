import secrets
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.security import APIKeyHeader

from bark_monitor.recorders.base_recorder import BaseRecorder
from bark_monitor.recorders.recording import Recording

API_TOKEN_HEADER = "X-Bark-Token"
"""Header used by clients (e.g. the Flutter app) to authenticate."""


def fasdtapi_webserver(
    app: FastAPI, recorder: BaseRecorder, auth_token: str | None = None
) -> None:
    """Add the web API routes to ``app``.

    When ``auth_token`` is not None all endpoints require it in the
    ``X-Bark-Token`` header: the web API controls the recorder
    (start/stop) and serves audio recorded inside a home, it should not
    be usable by anyone on the network. Set it when the server is bound
    to something else than localhost.
    """
    api_key_header = APIKeyHeader(name=API_TOKEN_HEADER, auto_error=False)

    def check_token(
        token: str | None = Depends(api_key_header),
    ) -> None:
        if auth_token is None:
            return
        if token is None or not secrets.compare_digest(token, auth_token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing bark monitor API token",
            )

    @app.post("/start")
    async def start(_token: None = Depends(check_token)) -> dict[str, str]:
        recorder.record()
        return {"result": "Started the recording"}

    @app.post("/stop")
    async def stop(_token: None = Depends(check_token)) -> dict[str, str]:
        recorder.stop()
        return {"result": "Stopped the recording"}

    @app.get("/status")
    async def get_status(_token: None = Depends(check_token)) -> dict[str, Any]:
        is_running = recorder.running
        return {"result": is_running}
        is_running = recorder.running
        return {"result": is_running}

    @app.get("/daily_activities")
    async def daily_activities(
        _token: None = Depends(check_token),
    ) -> dict[str, Any]:
        recording = Recording.read(
            output_folder=recorder.output_folder,
            sync_service=recorder.sync,
        )
        activities = recording.daily_activities_formated()
        return {"activities": activities}

    @app.get("/activities")
    async def activities(_token: None = Depends(check_token)) -> dict[str, Any]:
        recording = Recording.read(
            output_folder=recorder.output_folder,
            sync_service=recorder.sync,
        )
        activities = recording.activities_formated()
        return {"activities": activities}

    @app.get("/last_audio")
    async def last_audio(_token: None = Depends(check_token)) -> FileResponse:
        audio_folder = recorder.today_audio_folder
        audio_files = audio_folder.glob("*")
        if len(list(audio_files)) == 0:
            raise HTTPException(status_code=404, detail="No audio files found")
        audio_file = max(audio_files, key=lambda p: p.stat().st_ctime)
        return FileResponse(audio_file)

    @app.get("/time_barked")
    async def time_barked(_token: None = Depends(check_token)) -> dict[str, int]:
        recording = Recording.read(
            output_folder=recorder.output_folder,
            sync_service=recorder.sync,
        )
        return {"time barked": recording.time_barked.seconds}
