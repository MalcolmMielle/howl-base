import zipfile
from importlib.resources import files
from pathlib import Path
from typing import Callable

import numpy as np
from ai_edge_litert.interpreter import Interpreter

from bark_monitor.base_sync import BaseSync
from bark_monitor.recorders.wave_recorder import WaveRecorder

# The TFLite YamNet classification model takes a fixed 15600 sample (0.975 s)
# float32 waveform window and returns one aggregated 521-class score vector.
_WINDOW_SAMPLES = 15600


class YamnetRecorder(WaveRecorder):
    """A recorder using [Yamnet](https://tfhub.dev/google/lite-model/yamnet/classification/tflite/1) to
    detect dog barks.
    """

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
        model_path = Path(
            str(files("bark_monitor").joinpath("models/model.tflite"))
        )
        self._interpreter = Interpreter(str(model_path))
        self._interpreter.allocate_tensors()
        self._waveform_input_index = self._interpreter.get_input_details()[0][
            "index"
        ]
        self._scores_output_index = self._interpreter.get_output_details()[0][
            "index"
        ]
        labels_file = zipfile.ZipFile(model_path).open("yamnet_label_list.txt")
        self._labels = [
            label.decode("utf-8").strip() for label in labels_file.readlines()
        ]

        super().__init__(
            sync=sync,
            output_folder=output_folder,
            sampling_time_bark_seconds=sampling_time_bark_seconds,
            http_url=http_url,
            framerate=framerate,
            send_text_callback=send_text_callback,
        )

    def _detect_waveform(self, waveform: np.ndarray) -> str:
        data = waveform / np.float32(32767)

        # The model input is a fixed-size window: tile the (arbitrarily long)
        # waveform and average the per-window score vectors, mirroring the
        # frame-mean aggregation of the original TF YamNet pipeline.
        scores = []
        for start in range(0, len(data) - _WINDOW_SAMPLES + 1, _WINDOW_SAMPLES):
            self._interpreter.set_tensor(
                self._waveform_input_index,
                np.float32(data[start : start + _WINDOW_SAMPLES]),
            )
            self._interpreter.invoke()
            scores.append(self._interpreter.get_tensor(self._scores_output_index)[0])

        if len(scores) == 0:
            # Window shorter than the model input: zero-pad a single window.
            padded = np.zeros(_WINDOW_SAMPLES, dtype=np.float32)
            padded[: len(data)] = data
            self._interpreter.set_tensor(self._waveform_input_index, padded)
            self._interpreter.invoke()
            scores.append(self._interpreter.get_tensor(self._scores_output_index)[0])

        return self._labels[np.mean(scores, axis=0).argmax()]
