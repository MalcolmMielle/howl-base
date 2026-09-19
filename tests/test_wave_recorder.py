import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from bark_monitor.fake_sync import FakeSync
from bark_monitor.recorders.wave_recorder import WaveRecorder

DEADLINE_SECONDS = 10


class StubStream:
    """pyaudio stand-in that fails like a closed stream once stopped."""

    def __init__(self, chunk: int) -> None:
        self._chunk = chunk
        self.closed = False
        self.reads = 0

    def read(self, num_frames: int, exception_on_overflow: bool = False) -> bytes:
        if self.closed:
            # The exact failure a stopped stream produces in pyaudio.
            raise OSError(-9988, "Stream closed")
        self.reads += 1
        return b"\x00" * (num_frames * 2)  # int16 silence

    def stop_stream(self) -> None:
        self.closed = True

    def close(self) -> None:
        self.closed = True


class StubWaveRecorder(WaveRecorder):
    """WaveRecorder with the audio backend and detection stubbed out."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.detections = 0

    def _detect_waveform(self, waveform: np.ndarray) -> str:
        self.detections += 1
        return "Dog"

    def _start_stream(self) -> None:
        self._stream = StubStream(self._chunk)


class TestRecordLoop(unittest.TestCase):
    def test_stream_stays_open_across_analysis_passes(self) -> None:
        # Regression test: the SQLite refactor moved _stop_stream() from
        # the end of _record_loop into _analyse_waveform, closing the
        # stream after the first detection pass and killing the record
        # thread with "OSError: [Errno -9988] Stream closed".
        with TemporaryDirectory() as tmp:
            recorder = StubWaveRecorder(
                sync=FakeSync(),
                output_folder=Path(tmp),
                sampling_time_bark_seconds=1,
                framerate=16000,
                chunk=4096,
            )
            recorder.running = True
            loop = threading.Thread(target=recorder._record_loop)
            loop.start()
            try:
                deadline = time.monotonic() + DEADLINE_SECONDS
                while recorder.detections < 3 and time.monotonic() < deadline:
                    if not loop.is_alive():
                        self.fail("record thread died before three analysis passes")
                    time.sleep(0.01)
                self.assertGreaterEqual(
                    recorder.detections,
                    3,
                    "record thread did not survive three analysis passes",
                )
            finally:
                recorder.running = False
                loop.join(timeout=DEADLINE_SECONDS)

            self.assertFalse(loop.is_alive(), "record thread did not exit on stop")
            stream = recorder._stream
            assert isinstance(stream, StubStream)
            self.assertTrue(stream.closed, "stream not stopped after the loop ended")

    def test_analyse_waveform_does_not_stop_stream(self) -> None:
        # Direct pin: an analysis pass must leave the stream open.
        with TemporaryDirectory() as tmp:
            recorder = StubWaveRecorder(
                sync=FakeSync(),
                output_folder=Path(tmp),
                sampling_time_bark_seconds=1,
                framerate=16000,
                chunk=4096,
            )
            stream = StubStream(recorder._chunk)
            recorder._stream = stream

            waveform = np.zeros(16000, dtype=np.int16)
            recorder._analyse_waveform(waveform)

            self.assertFalse(stream.closed, "_analyse_waveform stopped the stream")


if __name__ == "__main__":
    unittest.main()
