from bark_monitor import logger
from bark_monitor.bots.very_bark_telegram_bot import VeryBarkTelegramBot
from bark_monitor.cli.get_param import Parameters, parse_cli_args
from bark_monitor.cli.build_sync import build_sync_service
from bark_monitor.recorders.yamnet_recorder import YamnetRecorder


def main() -> None:
    logger.warning(
        "\n\n\n/*************\nIMPORTANT: If using the snap make sure to plug all the"
        " available slots with "
        "`sudo snap connect bark-monitor:XXX`.\n"
        "See available slots with `snap connections bark-monitor`\n/*************\n\n\n"
    )

    parameters = parse_cli_args(Parameters)

    sync_service = build_sync_service(parameters)
    if parameters.api_key is None:
        raise RuntimeError("Please provide a Telegram bot API key")

    bot = VeryBarkTelegramBot(
        sync=sync_service,
        api_key=parameters.api_key,
        config_folder=parameters.config_folder,
        accept_new_users=parameters.accept_new_users,
    )

    recorder = YamnetRecorder(
        sync=sync_service,
        output_folder=parameters.output_folder,
        sampling_time_bark_seconds=parameters.sampling_time_bark_seconds,
        http_url=parameters.thingsboard_uri,
        framerate=parameters.microphone_framerate,
        send_text_callback=bot.send_text,
    )
    bot.start(recorder)


if __name__ == "__main__":
    main()
