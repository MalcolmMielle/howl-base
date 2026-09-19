"""Shared loading of the YamNet TFLite model, its label list, and scoring."""

import zipfile
from importlib.resources import files
from pathlib import Path

import numpy as np
from ai_edge_litert.interpreter import Interpreter


class YamnetModel:
    """The packaged YamNet TFLite model, ready to score int16 waveforms."""

    # The TFLite YamNet classification model takes a fixed 15600 sample (0.975 s)
    # float32 waveform window and returns one aggregated 521-class score vector.
    # https://tfhub.dev/google/lite-model/yamnet/classification/tflite/1
    WINDOW_SAMPLES = 15600
    INT16_MAX = 32767

    def __init__(self) -> None:
        model_path = Path(str(files("bark_monitor").joinpath("models/model.tflite")))
        self.interpreter = Interpreter(str(model_path))
        self.interpreter.allocate_tensors()
        self._waveform_input_index = self.interpreter.get_input_details()[0]["index"]
        self._scores_output_index = self.interpreter.get_output_details()[0]["index"]
        labels_file = zipfile.ZipFile(model_path).open("yamnet_label_list.txt")
        self.labels = [
            label.decode("utf-8").strip() for label in labels_file.readlines()
        ]

    def score_window(self, window: np.ndarray) -> np.ndarray:
        """Score one fixed-size float32 window (len == WINDOW_SAMPLES)."""
        self.interpreter.set_tensor(self._waveform_input_index, window)
        self.interpreter.invoke()
        return self.interpreter.get_tensor(self._scores_output_index)[0]

    def score_waveform(self, waveform: np.ndarray) -> np.ndarray:
        """Mean score vector over the WINDOW_SAMPLES tiles of a waveform.

        Tiles an arbitrarily long (int16, 16 kHz) waveform into fixed-size
        windows and averages the per-window score vectors, mirroring the
        frame-mean aggregation of the original TF YamNet pipeline. A window
        shorter than the model input is zero-padded.
        """
        data = waveform / np.float32(YamnetModel.INT16_MAX)
        scores = []
        for start in range(
            0, len(data) - YamnetModel.WINDOW_SAMPLES + 1, YamnetModel.WINDOW_SAMPLES
        ):
            scores.append(
                self.score_window(
                    np.float32(data[start : start + YamnetModel.WINDOW_SAMPLES])
                )
            )
        if len(scores) == 0:
            padded = np.zeros(YamnetModel.WINDOW_SAMPLES, dtype=np.float32)
            padded[: len(data)] = data
            scores.append(self.score_window(padded))
        return np.mean(scores, axis=0)
