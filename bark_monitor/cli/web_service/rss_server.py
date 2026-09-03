import uvicorn
from fastapi import FastAPI
from fastapi_rss import RSSFeed, RSSResponse

from bark_monitor.cli.get_param import parse_cli_args
from bark_monitor.cli.build_sync import build_sync_service
from bark_monitor.cli.web_service.rss_param import RSSParameters
from bark_monitor.cli.web_service.web_server_param import WebServerParameters
from bark_monitor.recorders.recording import Recording

def main() -> None:
    parameters = parse_cli_args(WebServerParameters)
    rss_parameters = RSSParameters.from_webserver(parameters)

    sync_service = build_sync_service(parameters)

    app = FastAPI()

    @app.get("/")
    async def rss_feed() -> RSSResponse:
        recording = Recording.read(
            output_folder=rss_parameters.output_folder,
            sync_service=sync_service,
        )
        feed = RSSFeed(**(recording.feed_data))
        return RSSResponse(content=feed)

    uvicorn.run(app, host=rss_parameters.server_url, port=8001)


if __name__ == "__main__":
    main()
