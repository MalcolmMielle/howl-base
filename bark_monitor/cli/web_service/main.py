import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from bark_monitor import logger
from bark_monitor.cli.build_sync import build_sync_service
from bark_monitor.cli.get_param import parse_cli_args
from bark_monitor.cli.web_service.fastapi_server import fasdtapi_webserver
from bark_monitor.cli.web_service.web_server_param import WebServerParameters
from bark_monitor.recorders.yamnet_recorder import YamnetRecorder


def main() -> None:
    logger.warning(
        "\n\n\n/*************\nIMPORTANT: If using the snap make sure to plug all the"
        " available slots with "
        "`sudo snap connect bark-monitor:XXX`.\n"
        "See available slots with `snap connections bark-monitor`\n/*************\n\n\n"
    )

    parameters = parse_cli_args(WebServerParameters)

    assert (
        parameters.nextcloud_parameters is not None
        or (parameters.google_creds is not None)
        or parameters.cloud_parameters is not None
    )
    sync_service = build_sync_service(parameters)

    recorder = YamnetRecorder(
        sync=sync_service,
        output_folder=parameters.output_folder,
        sampling_time_bark_seconds=parameters.sampling_time_bark_seconds,
        http_url=parameters.thingsboard_uri,
        framerate=parameters.microphone_framerate,
    )

    app = FastAPI()

    assert parameters.other_origins is not None
    app.add_middleware(
        CORSMiddleware,
        allow_origins=parameters.other_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    fasdtapi_webserver(app=app, recorder=recorder, auth_token=parameters.server_token)

    uvicorn.run(app, host=parameters.server_url, port=8000)


if __name__ == "__main__":
    main()
