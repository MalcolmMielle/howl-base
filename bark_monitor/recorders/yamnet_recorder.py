from pathlib import Path
from typing import Callable

import numpy as np

from bark_monitor.base_sync import BaseSync
from bark_monitor.recorders.wave_recorder import WaveRecorder
from bark_monitor.recorders.yamnet_model import YamnetModel


class YamnetRecorder(WaveRecorder):
    """A recorder using [Yamnet](https://tfhub.dev/google/lite-model/yamnet/classification/tflite/1) to
    detect dog barks.
    """  # noqa: E501

    def __init__(
        self,
        sync: BaseSync,
        output_folder: Path,
        sampling_time_bark_seconds: int = 1,
        http_url: str | None = None,
        framerate: int = 16000,
        send_text_callback: Callable[[str], None] | None = None,
    ) -> None:
        """
        `api_key` is the key of telegram bot and `config_folder` is the folder with the
        chats config for telegram bot. `output_folder` define where to save the
        recordings. If `accept_new_users` is True new users can register to the telegram
        bot---defaults to False. The ML model is run every `sampling_time_bark_seconds`
        on the recording---defaults to 30.
        """
        self._model = YamnetModel()

        super().__init__(
            sync=sync,
            output_folder=output_folder,
            sampling_time_bark_seconds=sampling_time_bark_seconds,
            http_url=http_url,
            framerate=framerate,
            send_text_callback=send_text_callback,
        )

    def _detect_waveform(self, waveform: np.ndarray) -> str:
        scores = self._model.score_waveform(waveform)
        return self._model.labels[scores.argmax()]
