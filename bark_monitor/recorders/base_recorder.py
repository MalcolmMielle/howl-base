import logging
import threading
import wave
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path
from typing import Callable

import pyaudio

from bark_monitor.google_sync import BaseSync
from bark_monitor.recorders.recording import Recording

logger = logging.getLogger("bark_monitor.recorder")


def _open_device(
    interface: "pyaudio.PyAudio",
    device_index: int | None,
    sample_format: int,
    channels: int,
    framerate: int,
    chunk: int,
) -> "pyaudio.Stream":
    """Open one capture device, ``device_index=None`` meaning the default."""
    if device_index is None:
        return interface.open(
            format=sample_format,
            channels=channels,
            rate=framerate,
            frames_per_buffer=chunk,
            input=True,
        )
    return interface.open(
        format=sample_format,
        channels=channels,
        rate=framerate,
        frames_per_buffer=chunk,
        input=True,
        input_device_index=device_index,
    )


def open_input_stream(
    interface: "pyaudio.PyAudio",
    sample_format: int,
    channels: int,
    framerate: int,
    chunk: int,
) -> tuple["pyaudio.Stream", int]:
    """Open a capture stream, adapting device and rate when needed.

    Returns ``(stream, effective_framerate)``. Neither the "default"
    device nor the requested framerate is guaranteed to work: without a
    user session (the snap daemon records at boot, as root) there is no
    sound server, so the default can be a card without capture channels,
    and raw hardware devices often reject 16 kHz (no sound server is left
    to convert rates). The order of attempts keeps the user's default
    device when possible:

    1. default device at ``framerate``;
    2. default device at its own ``defaultSampleRate``;
    3. every other capture-capable device at ``framerate``;
    4. every other capture-capable device at its ``defaultSampleRate``.

    :raises OSError: when no input device can be opened (the error from
      the default device, with every candidate's failure logged).
    """
    default_error: OSError | None = None
    try:
        return (
            _open_device(interface, None, sample_format, channels, framerate, chunk),
            framerate,
        )
    except OSError as error:
        default_error = error
        logger.warning(
            "Default audio input device failed at %s Hz (%s); looking "
            "for a device/rate that works.",
            framerate,
            error,
        )

    default_index: int | None = None
    native_rate: int | None = None
    try:
        default_info = interface.get_default_input_device_info()
        default_index = default_info["index"]
        native_rate = int(default_info["defaultSampleRate"])
    except (OSError, KeyError, TypeError):
        pass

    # The default device is the system's chosen microphone: keep it if a
    # different rate is all it takes.
    if default_index is not None and native_rate not in (None, framerate):
        try:
            stream = _open_device(
                interface, default_index, sample_format, channels, native_rate, chunk
            )
            logger.warning(
                "Recording from the default device at its native %s Hz "
                "instead of %s Hz.",
                native_rate,
                framerate,
            )
            return stream, native_rate
        except OSError as error:
            logger.warning(
                "Default audio device failed at %s Hz: %s", native_rate, error
            )

    for candidate in range(interface.get_device_count()):
        if candidate == default_index:
            continue  # already tried above
        try:
            info = interface.get_device_info_by_index(candidate)
        except OSError:
            continue
        if info.get("maxInputChannels", 0) < 1:
            continue  # playback-only device
        # Prefer the configured rate; fall back to the device's native one.
        rates = [framerate]
        native = info.get("defaultSampleRate")
        if native is not None and native != framerate:
            rates.append(int(native))
        for rate in rates:
            try:
                stream = _open_device(
                    interface, candidate, sample_format, channels, rate, chunk
                )
            except OSError as candidate_error:
                logger.warning(
                    "Audio device %s (%r) failed at %s Hz: %s",
                    candidate,
                    info.get("name"),
                    rate,
                    candidate_error,
                )
                continue
            logger.info(
                "Recording from audio device %s (%r) at %s Hz.",
                candidate,
                info.get("name"),
                rate,
            )
            return stream, rate

    assert default_error is not None  # only reachable after a failed default
    raise default_error


class BaseRecorder(ABC):
    def __init__(
        self,
        sync: BaseSync,
        output_folder: Path,
        framerate: int = 44100,
        chunk: int = 4096,
        send_text_callback: Callable[[str], None] | None = None,
    ) -> None:
        self.running = False
        self.is_paused = False

        self._chunk = chunk  # Record in chunks of 1024 samples
        self._sample_format = pyaudio.paInt16  # 16 bits per sample
        self._channels = 1
        self._fs = framerate

        self._frames: list[bytes] = []  # Initialize array to store frames

        self._t: threading.Thread | None = None

        self._pyaudio_interface: pyaudio.PyAudio | None = None
        self._stream: pyaudio.Stream | None = None

        self._bark_logger = logging.getLogger("bark_monitor")

        self.output_folder = output_folder

        self._bark_logger.info("Starting bot")
        self._sync = sync

        self.send_text_callback = send_text_callback

    @property
    def sync(self) -> BaseSync:
        return self._sync

    @property
    def audio_folder(self) -> Path:
        audio_path = Path(self.output_folder, "audio")
        if not audio_path.exists():
            audio_path.mkdir(parents=True)
        return audio_path

    @property
    def today_audio_folder(self) -> Path:
        return Path(
            self.audio_folder,
            datetime.now().strftime("%d-%m-%Y"),
        )

    @property
    def _filename(self) -> Path:
        now = datetime.now().strftime("%d-%m-%Y_%H-%M-%S")
        filename = Path(
            self.today_audio_folder,
            now + ".wav",
        )
        if not filename.parent.exists():
            filename.parent.mkdir(parents=True)
        return filename.absolute()

    def _init(self):
        recording = Recording.read(self.output_folder, sync_service=self._sync)
        recording.start = datetime.now()
        self.running = True

    def record(self) -> None:
        self._init()
        self._record()

    def stop(self) -> None:
        self.running = False
        recording = Recording.read(self.output_folder, sync_service=self._sync)
        recording.end(datetime.now())

        # Sync
        recording.upload(self._sync)
        self._sync.save_audio(self.audio_folder)

        self._stop()

    def _stop(self) -> None:
        if self._t is None:
            return
        self._t.join()

    def _save_recording(self, frames: list[bytes], prefix: str | None = None) -> Path:
        """Save a recording of `frames` to `self._filename`.

        :return: the path at which the recording is saved.
        """
        filepath = self._filename
        if prefix is not None:
            filepath = Path(self.today_audio_folder, prefix + " " + self._filename.name)
        file = self._save_recording_to(frames, filepath)
        if self.send_text_callback is not None:
            self.send_text_callback(
                "Save file: "
                + str(filepath)
                + ".\nDownload it with \n\n ```\n/audio "
                + filepath.name
                + "\n```"
            )
        return file

    def _save_recording_to(self, frames: list[bytes], filepath: Path) -> Path:
        """Save a recording of `frames` to `filepath`.

        :return: the path at which the recording is saved.
        """
        # Save the recorded data as a WAV file
        assert self._pyaudio_interface is not None
        wf = wave.open(str(filepath), "wb")
        wf.setnchannels(self._channels)
        wf.setsampwidth(self._pyaudio_interface.get_sample_size(self._sample_format))
        wf.setframerate(self._fs)
        wf.writeframes(b"".join(frames))
        wf.close()
        return filepath

    def _start_stream(self) -> None:
        self._pyaudio_interface = pyaudio.PyAudio()  # Create an interface to PortAudio
        self._stream, effective_framerate = open_input_stream(
            self._pyaudio_interface,
            sample_format=self._sample_format,
            channels=self._channels,
            framerate=self._fs,
            chunk=self._chunk,
        )
        if effective_framerate != self._fs:
            # Durations, WAV headers and detection resampling all follow the
            # rate the microphone actually delivers.
            logger.info(
                "Capturing at %s Hz instead of the configured %s Hz.",
                effective_framerate,
                self._fs,
            )
            self._fs = effective_framerate

    def _stop_stream(self) -> None:
        if self._stream is not None:
            # Stop and close the stream
            self._stream.stop_stream()
            self._stream.close()

        if self._pyaudio_interface is not None:
            # Terminate the PortAudio interface
            self._pyaudio_interface.terminate()

    def _record(self) -> None:
        self._t = threading.Thread(target=self._record_loop)
        self._t.start()

    @abstractmethod
    def _record_loop(self) -> None:
        raise NotImplementedError("abstract")
