"""Encodes a camera's G.711 audio as AAC, timed by the camera's own clock."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

from .const import LOGGER

if TYPE_CHECKING:
    from tuya_ipc_p2p_sdk import AudioFrame

# An AAC frame always holds this many samples, and the encoder's first frame
# is one frame of lead-in ahead of the first sample it was given.
_SAMPLES_PER_FRAME = 1024

_ADTS_HEADER_LENGTH = 7
_ADTS_SYNC = 0xFF
_ADTS_SYNC_MASK = 0xF6
_ADTS_SYNC_BITS = 0xF0

# The capture times jitter by a few milliseconds around the sample clock, which
# is not worth correcting. Past this, audio really was lost or the two clocks
# have drifted apart, and the sample count is brought back to the capture time.
_RESYNC_THRESHOLD_MS = 150
_MAX_FILL_MS = 2000

_BITRATE = "32k"
_SHUTDOWN_GRACE_SECONDS = 2

# How ffmpeg names the two G.711 formats as raw input, and what silence is in
# each of them.
_INPUT_FORMATS = {"pcm_alaw": "alaw", "pcm_mulaw": "mulaw"}
_SILENCE = {"pcm_alaw": b"\xd5", "pcm_mulaw": b"\xff"}


def audio_encoder_arguments(codec: str, sample_rate: int) -> list[str]:
    """
    Return the ffmpeg arguments that turn raw G.711 into ADTS-framed AAC.

    The camera's audio is G.711, which neither HLS nor MPEG-TS carries. AAC is
    what Home Assistant's stream pipeline keeps, and ADTS is the framing it has
    inside MPEG-TS. Every frame is flushed as it is encoded, since a buffered
    frame is sound that arrives late.
    """
    return [
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "error",
        "-fflags",
        "+nobuffer",
        "-probesize",
        "32",
        "-analyzeduration",
        "0",
        "-f",
        _INPUT_FORMATS[codec],
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        "-i",
        "pipe:0",
        "-vn",
        "-c:a",
        "aac",
        "-b:a",
        _BITRATE,
        "-flush_packets",
        "1",
        "-f",
        "adts",
        "pipe:1",
    ]


class MomcozyBabyMonitorAudioEncoder:
    """
    Runs one ffmpeg process that encodes a camera's audio for one consumer.

    Raw samples carry no timestamps, so each encoded frame is timed by counting
    samples from the capture time of the first one. Where the camera's capture
    times show that audio went missing, silence of that length is written in
    its place, which keeps the count — and with it the lip sync — honest
    without restarting the encoder.
    """

    def __init__(self, ffmpeg_binary: str, codec: str, sample_rate: int) -> None:
        """Describe the audio to encode; nothing runs until it is started."""
        self._ffmpeg_binary = ffmpeg_binary
        self._codec = codec
        self._sample_rate = sample_rate
        self._silence = _SILENCE[codec]
        self._process: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task[None] | None = None
        self._ready: list[tuple[int, bytes]] = []
        self._base_ms: int | None = None
        self._samples_written = 0
        self._frames_read = 0

    @staticmethod
    def supports(codec: str | None) -> bool:
        """Whether audio in this encoding can be encoded."""
        return codec in _INPUT_FORMATS

    async def async_start(self) -> None:
        """Start the encoder process and begin collecting what it produces."""
        self._process = await asyncio.create_subprocess_exec(
            self._ffmpeg_binary,
            *audio_encoder_arguments(self._codec, self._sample_rate),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self._reader = asyncio.create_task(self._async_read())

    def write(self, frame: AudioFrame) -> None:
        """Hand one run of samples to the encoder."""
        process = self._process
        if process is None or process.stdin is None or process.returncode is not None:
            return
        if frame.codec != self._codec or frame.sample_rate != self._sample_rate:
            return
        if self._base_ms is None:
            self._base_ms = frame.timestamp_ms
        expected_ms = self._base_ms + self._samples_written * 1000 // self._sample_rate
        behind_ms = frame.timestamp_ms - expected_ms
        if behind_ms < -_RESYNC_THRESHOLD_MS:
            # More samples than time has passed: let the clock catch up.
            return
        data = frame.data
        if behind_ms > _RESYNC_THRESHOLD_MS:
            fill_ms = min(behind_ms, _MAX_FILL_MS)
            # A gap too long to fill is skipped instead, by moving the origin.
            self._base_ms += behind_ms - fill_ms
            data = self._silence * (fill_ms * self._sample_rate // 1000) + data
        self._samples_written += len(data)
        with contextlib.suppress(BrokenPipeError, ConnectionResetError, RuntimeError):
            process.stdin.write(data)

    def take(self) -> list[tuple[int, bytes]]:
        """Return the frames encoded since the last call, each with its capture time."""
        ready = self._ready
        self._ready = []
        return ready

    async def _async_read(self) -> None:
        """Split the encoder's output into frames and time each one."""
        process = self._process
        if process is None or process.stdout is None:
            return
        buffer = bytearray()
        with contextlib.suppress(ConnectionResetError, BrokenPipeError):
            while chunk := await process.stdout.read(4096):
                buffer += chunk
                for frame in _split_adts(buffer):
                    self._ready.append((self._frame_time_ms(), frame))
                    self._frames_read += 1
        LOGGER.debug("The audio encoder stopped after %s frames", self._frames_read)

    def _frame_time_ms(self) -> int:
        """Return the capture time of the first sample in the next frame."""
        samples = (self._frames_read - 1) * _SAMPLES_PER_FRAME
        return (self._base_ms or 0) + samples * 1000 // self._sample_rate

    async def async_close(self) -> None:
        """Stop the encoder, killing it if it does not go quietly."""
        reader = self._reader
        self._reader = None
        if reader is not None:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader
        process = self._process
        self._process = None
        if process is None or process.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            process.terminate()
        try:
            async with asyncio.timeout(_SHUTDOWN_GRACE_SECONDS):
                await process.wait()
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()


def _split_adts(buffer: bytearray) -> list[bytes]:
    """Cut the whole ADTS frames off the front of a buffer."""
    frames: list[bytes] = []
    while len(buffer) >= _ADTS_HEADER_LENGTH:
        if buffer[0] != _ADTS_SYNC or buffer[1] & _ADTS_SYNC_MASK != _ADTS_SYNC_BITS:
            del buffer[0]
            continue
        length = ((buffer[3] & 0x03) << 11) | (buffer[4] << 3) | (buffer[5] >> 5)
        if length < _ADTS_HEADER_LENGTH:
            del buffer[0]
            continue
        if len(buffer) < length:
            break
        frames.append(bytes(buffer[:length]))
        del buffer[:length]
    return frames
