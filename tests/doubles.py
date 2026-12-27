"""Shared constants and the test double that stands in for an SDK stream."""

from __future__ import annotations

import asyncio
from base64 import b64decode
from dataclasses import dataclass

DEVICE_ID = "eb32bf0cd7c898317cxwf9"
LOCAL_KEY = "0123456789abcdef"

# A real 64x48 JPEG, so the tests that run the encoder feed it something it
# can actually decode rather than a placeholder that would make ffmpeg exit.
JPEG = b64decode(
    "/9j/4AAQSkZJRgABAgAAAQABAAD//gAQTGF2YzYyLjI4LjEwMgD/2wBDAAgoKC8oLzc3Nzc3"
    "N0E8QUNDQ0FBQUFDQ0NISEhVVVVISEhDQ0hIUFBVVVxfXFdXVVdfX2RkZHh4c3OMjJGsrM//"
    "xABKAAEAAAAAAAAAAAAAAAAAAAAAAQEAAAAAAAAAAAAAAAAAAAAAEAEAAAAAAAAAAAAAAAAA"
    "AAAAEQEAAAAAAAAAAAAAAAAAAAAA/8AAEQgAMABAAwEiAAIRAAMRAP/aAAwDAQACEQMRAD8A"
    "AAAAAAAAAAAAAAAAAAAAAAAA/9k="
)

ENTRY_DATA = {
    "email": "user@example.com",
    "password": "hunter2",
    "country_code": "DE",
    "region": "eu",
    "cameras": [{"device_id": DEVICE_ID, "name": "Feeder", "local_key": LOCAL_KEY}],
}

# What a camera with a card, a thermometer and a recent detection reports.
CAMERA_STATES = {
    DEVICE_ID: {
        "name": "Feeder",
        "online": True,
        "local_key": LOCAL_KEY,
        "firmware_version": "1.2.3",
        "data_points": {
            "101": True,
            "103": False,
            "104": True,
            "105": False,
            "106": "1",
            "108": "0",
            "109": "2097152|524288|1572864",
            "110": 1,
            "134": True,
            "139": False,
            "140": "2",
            "142": 215,
            "150": True,
            "151": "2",
            "160": 50,
            "167": False,
            "168": False,
            "192": 60,
            "193": 40,
            "197": False,
            "233": "0",
            "234": "3",
            "235": 30,
            "236": False,
            "240": 300,
            "241": 180,
            "247": False,
            "248": "4",
        },
        "last_event": {"type": "sound", "timestamp": 1_700_000_000},
    },
}


@dataclass(frozen=True)
class FakeVideoFrame:
    """Stands in for the SDK's video frame; the integration only reads it."""

    codec: str
    data: bytes
    keyframe: bool
    timestamp_ms: int
    width: int = 1920
    height: int = 1080
    fps: int = 25


def video_frame(
    index: int, *, codec: str = "h265", keyframe: bool = False, size: int = 400
) -> FakeVideoFrame:
    """Build a frame whose payload is recognisable in whatever carries it."""
    return FakeVideoFrame(
        codec=codec,
        data=b"\x00\x00\x00\x01" + f"frame-{index}-".encode() + bytes(size),
        keyframe=keyframe,
        timestamp_ms=1_700_000_000_000 + index * 40,
    )


@dataclass(frozen=True)
class FakeAudioFrame:
    """Stands in for the SDK's audio frame; the integration only reads it."""

    data: bytes
    timestamp_ms: int
    codec: str = "pcm_alaw"
    sample_rate: int = 16000
    channels: int = 1


def audio_frame(
    index: int, *, codec: str = "pcm_alaw", size: int = 256
) -> FakeAudioFrame:
    """Build a run of samples timed the way a camera times its packets."""
    return FakeAudioFrame(
        data=bytes([index % 256]) * size,
        timestamp_ms=1_700_000_000_000 + index * 16,
        codec=codec,
    )


def deliver_media(
    stream: FakeCameraStream,
    *frames: FakeVideoFrame | FakeAudioFrame,
    interval_seconds: float = 0.02,
) -> None:
    """
    Make a fake stream send audio beside its video, the way a newer SDK does.

    The frames are spaced out, since the audio goes through an encoder process
    that needs a moment to answer.
    """
    video = [frame for frame in frames if isinstance(frame, FakeVideoFrame)]
    audio = [frame for frame in frames if isinstance(frame, FakeAudioFrame)]
    stream.deliver_video(*video)
    stream.audio_codec = audio[0].codec if audio else None
    stream.audio_sample_rate = audio[0].sample_rate if audio else None

    async def async_media_frames():
        for frame in frames:
            yield frame
            await asyncio.sleep(interval_seconds)

    stream.async_media_frames = async_media_frames


class FakeCameraStream:
    """Stands in for the SDK's supervised stream, driven by the tests."""

    def __init__(self, device_id: str, local_key: str, motion_sensitivity: float):
        self.device_id = device_id
        self.local_key = local_key
        self.motion_sensitivity = motion_sensitivity
        self.running = False
        self.streaming = False
        self.motion_detected = False
        self.needs_power_cycle = False
        self.last_frame: bytes | None = None
        self.last_keyframe: FakeVideoFrame | None = None
        self.video_frames: list[FakeVideoFrame] = []
        self.viewer_count = 0
        self.start_calls = 0
        self.stop_calls = 0
        self.retry_calls = 0
        self.frames: list[bytes] = []
        self._listeners: list = []

    def add_state_listener(self, listener):
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def deliver(self, frame: bytes = JPEG) -> None:
        self.last_frame = frame
        self.streaming = True
        self.notify()

    def deliver_video(self, *frames: FakeVideoFrame) -> None:
        """Queue video frames for the next consumer, the way a session would."""
        self.video_frames.extend(frames)
        keyframes = [frame for frame in self.video_frames if frame.keyframe]
        self.last_keyframe = keyframes[-1] if keyframes else None
        self.streaming = True
        self.notify()

    @property
    def video_codec(self) -> str | None:
        return self.last_keyframe.codec if self.last_keyframe is not None else None

    async def async_video_frames(self):
        for frame in self.video_frames:
            self.viewer_count = 1
            if frame.keyframe:
                self.last_keyframe = frame
            yield frame
        self.viewer_count = 0
        await asyncio.sleep(0)

    async def async_start(self) -> None:
        self.running = True
        self.start_calls += 1

    async def async_stop(self) -> None:
        self.running = False
        self.streaming = False
        self.stop_calls += 1

    async def async_retry_now(self) -> None:
        self.retry_calls += 1
        self.needs_power_cycle = False
        if not self.running:
            await self.async_start()
        self.notify()

    async def async_close(self) -> None:
        await self.async_stop()

    async def async_wait_for_frame(self, timeout_seconds: float) -> bytes | None:
        del timeout_seconds
        return self.last_frame

    async def async_frames(self):
        for frame in self.frames:
            self.viewer_count = 1
            yield frame
        self.viewer_count = 0
        await asyncio.sleep(0)
