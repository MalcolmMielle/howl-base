"""open_input_stream: recording without a session sound server.

The snap's recording daemon runs at boot, as root, with no user
session — no PulseAudio/PipeWire socket exists for it, so the
"default" device can be unusable (a card without capture channels, or
a sound server this process cannot reach) and raw hardware devices
often reject 16 kHz. ``open_input_stream`` adapts device and rate;
these tests script that behavior with a fake PyAudio.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from bark_monitor.fake_sync import FakeSync
from bark_monitor.recorders.base_recorder import open_input_stream
from bark_monitor.recorders.wave_recorder import WaveRecorder

FORMAT = 8  # paInt16; only ever passed through


class FakeStream:
    """Minimal pyaudio.Stream."""

    def __init__(self, device_index: int, rate: int) -> None:
        self.device_index = device_index
        self.rate = rate

    def read(self, num_frames: int, exception_on_overflow: bool = False) -> bytes:
        return b"\x00" * (num_frames * 2)

    def stop_stream(self) -> None:
        pass

    def close(self) -> None:
        pass


class FakePyAudio:
    """pyaudio.PyAudio stand-in with scripted devices.

    ``devices`` is a list of dicts: ``index`` (implicit by position),
    ``name``, ``maxInputChannels``, ``defaultSampleRate`` and the set
    of ``rates`` the device accepts. ``default_index=None`` means
    ``get_default_input_device_info`` fails (no default device).
    """

    def __init__(self, devices: list[dict], default_index: int | None) -> None:
        self.devices = devices
        self.default_index = default_index
        self.opened: list[tuple[int, int]] = []

    def get_device_count(self) -> int:
        return len(self.devices)

    def get_device_info_by_index(self, index: int) -> dict:
        return self.devices[index]

    def get_default_input_device_info(self) -> dict:
        if self.default_index is None:
            raise OSError(-9984, "Device unavailable")
        return self.devices[self.default_index]

    def open(
        self,
        format=None,
        channels=1,
        rate=None,
        frames_per_buffer=None,
        input=False,
        input_device_index=None,
    ) -> FakeStream:
        assert input, "the recorder only records"
        if input_device_index is None:
            if self.default_index is None:
                raise OSError(-9984, "Device unavailable")
            input_device_index = self.default_index
        device = self.devices[input_device_index]
        if device["maxInputChannels"] < 1:
            # what PortAudio does for a playback-only device
            raise OSError(-9996, "Invalid channel count")
        if rate not in device["rates"]:
            raise OSError(-9997, "Invalid sample rate")
        self.opened.append((input_device_index, rate))
        return FakeStream(input_device_index, rate)


def capture_device(
    name: str, rates: set[int], default: int, inputs: int = 1
) -> dict:
    return {
        "name": name,
        "maxInputChannels": inputs,
        "defaultSampleRate": default,
        "rates": rates,
    }


class TestOpenInputStream(unittest.TestCase):
    def test_default_device_at_requested_rate(self) -> None:
        interface = FakePyAudio(
            [capture_device("mic", {16000}, 16000)], default_index=0
        )
        stream, rate = open_input_stream(interface, FORMAT, 1, 16000, 4096)
        self.assertEqual(rate, 16000)
        self.assertEqual(interface.opened, [(0, 16000)])
        self.assertEqual(stream.device_index, 0)

    def test_default_device_at_its_native_rate(self) -> None:
        # The laptop this was developed on: the mic rejects 16 kHz but
        # records at 48 kHz — the default device must be kept.
        interface = FakePyAudio(
            [capture_device("mic", {44100, 48000}, 48000)], default_index=0
        )
        stream, rate = open_input_stream(interface, FORMAT, 1, 16000, 4096)
        self.assertEqual(rate, 48000)
        self.assertEqual(stream.device_index, 0)

    def test_falls_back_to_a_capture_capable_device(self) -> None:
        # A headless Pi: default is the HDMI card (no capture); the
        # microphone is a later device.
        interface = FakePyAudio(
            [
                capture_device("hdmi", {16000, 48000}, 48000, inputs=0),
                capture_device("mic", {16000}, 16000),
            ],
            default_index=0,
        )
        stream, rate = open_input_stream(interface, FORMAT, 1, 16000, 4096)
        self.assertEqual(rate, 16000)
        self.assertEqual(stream.device_index, 1)

    def test_candidate_at_its_native_rate(self) -> None:
        interface = FakePyAudio(
            [
                capture_device("hdmi", {16000, 48000}, 48000, inputs=0),
                capture_device("mic", {44100}, 44100),
            ],
            default_index=0,
        )
        stream, rate = open_input_stream(interface, FORMAT, 1, 16000, 4096)
        self.assertEqual(rate, 44100)
        self.assertEqual(stream.device_index, 1)

    def test_missing_default_info_still_scans(self) -> None:
        # PortAudio reports no default input device at all.
        interface = FakePyAudio(
            [
                capture_device("hdmi", {16000, 48000}, 48000, inputs=0),
                capture_device("mic", {16000}, 16000),
            ],
            default_index=None,
        )
        stream, rate = open_input_stream(interface, FORMAT, 1, 16000, 4096)
        self.assertEqual(rate, 16000)
        self.assertEqual(stream.device_index, 1)

    def test_every_failure_raises_the_default_error(self) -> None:
        interface = FakePyAudio(
            [
                capture_device("broken", set(), 8000),
                capture_device("hdmi", {16000}, 16000, inputs=0),
            ],
            default_index=0,
        )
        with self.assertRaises(OSError) as raised:
            open_input_stream(interface, FORMAT, 1, 16000, 4096)
        # The caller sees why the default device failed, not the last
        # candidate's error.
        self.assertEqual(raised.exception.args, (-9997, "Invalid sample rate"))


class TestStartStreamAdoptsRate(unittest.TestCase):
    def test_start_stream_uses_the_effective_framerate(self) -> None:
        fake = FakePyAudio([capture_device("mic", {48000}, 48000)], default_index=0)
        with TemporaryDirectory() as tmp:
            recorder = WaveRecorder(
                sync=FakeSync(),
                output_folder=Path(tmp),
                sampling_time_bark_seconds=None,
                framerate=16000,
            )
            with patch(
                "bark_monitor.recorders.base_recorder.pyaudio.PyAudio",
                return_value=fake,
            ):
                recorder._start_stream()
            self.assertEqual(recorder._fs, 48000)
            assert recorder._stream is not None
            self.assertEqual(recorder._stream.rate, 48000)


class TestAnalysisResamples(unittest.TestCase):
    def test_detection_receives_16khz_waveform(self) -> None:
        # Capturing at the microphone's native rate, the model still
        # must see 16 kHz audio.
        received: list[np.ndarray] = []

        class Recorder(WaveRecorder):
            def _detect_waveform(self, waveform: np.ndarray) -> str:
                received.append(waveform)
                return "Silence"

        with TemporaryDirectory() as tmp:
            recorder = Recorder(
                sync=FakeSync(),
                output_folder=Path(tmp),
                sampling_time_bark_seconds=None,
                framerate=48000,
            )
            recorder._analyse_waveform(np.zeros(48000, dtype=np.int16))
        self.assertEqual(len(received), 1)
        self.assertEqual(len(received[0]), 16000)


if __name__ == "__main__":
    unittest.main()
