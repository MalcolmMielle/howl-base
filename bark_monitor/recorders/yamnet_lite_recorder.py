from pathlib import Path
from typing import Callable

import numpy as np

from bark_monitor.base_sync import BaseSync
from bark_monitor.recorders.wave_recorder import WaveRecorder
from bark_monitor.recorders.yamnet_model import YamnetModel


class YamnetLiteRecorder(WaveRecorder):
    """https://tfhub.dev/google/lite-model/yamnet/classification/tflite/1"""

    def __init__(
        self,
        sync: BaseSync,
        output_folder: Path,
        http_url: str | None = None,
        framerate: int = 16000,
        send_text_callback: Callable[[str], None] | None = None,
    ) -> None:
        self._model = YamnetModel()

        super().__init__(
            sync=sync,
            output_folder=output_folder,
            sampling_time_bark_seconds=None,
            http_url=http_url,
            framerate=framerate,
            chunk=YamnetModel.WINDOW_SAMPLES,
            send_text_callback=send_text_callback,
        )

    def _detect_waveform(self, waveform: np.ndarray) -> str:
        data = waveform / np.float32(YamnetModel.INT16_MAX)

        if data.shape[0] != YamnetModel.WINDOW_SAMPLES:
            raise RuntimeError("Wrong sample size for tf lite Yamnet model")

        scores = self._model.score_window(np.float32(data))
        return self._model.labels[scores.argmax()]
