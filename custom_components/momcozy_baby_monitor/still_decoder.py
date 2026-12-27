"""Cuts a JPEG still out of a camera's H.264 or H.265 stream."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

from .const import LOGGER

if TYPE_CHECKING:
    from tuya_ipc_p2p_sdk import VideoFrame

_DECODE_TIMEOUT_SECONDS = 10

_DEMUXERS = {"h264": "h264", "h265": "hevc"}


def still_arguments(codec: str) -> list[str]:
    """Return the ffmpeg arguments that decode one key frame into a JPEG."""
    return [
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "error",
        "-f",
        _DEMUXERS[codec],
        "-i",
        "pipe:0",
        "-frames:v",
        "1",
        "-q:v",
        "3",
        "-f",
        "mjpeg",
        "pipe:1",
    ]


class MomcozyBabyMonitorStillDecoder:
    """
    Decodes key frames into JPEG stills, one ffmpeg run per key frame.

    A key frame decodes on its own, so a still costs one short-lived process
    and no running decoder: nothing is decoded while nobody asks for a picture.
    The last still is kept per camera, because a dashboard asks for the same
    one many times over before the camera produces the next key frame.
    """

    def __init__(self, ffmpeg_binary: str) -> None:
        """Bind the decoder to the ffmpeg binary Home Assistant resolved."""
        self._ffmpeg_binary = ffmpeg_binary
        self._cache: dict[str, tuple[VideoFrame, bytes]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def async_decode(self, device_id: str, frame: VideoFrame) -> bytes | None:
        """Return the JPEG of one camera's key frame, decoding it at most once."""
        lock = self._locks.setdefault(device_id, asyncio.Lock())
        async with lock:
            cached = self._cache.get(device_id)
            if cached is not None and cached[0] is frame:
                return cached[1]
            image = await self._async_run(frame)
            if image is not None:
                self._cache[device_id] = (frame, image)
            return image

    def cached(self, device_id: str) -> bytes | None:
        """Return the last still decoded for one camera, however old it is."""
        cached = self._cache.get(device_id)
        return cached[1] if cached is not None else None

    async def _async_run(self, frame: VideoFrame) -> bytes | None:
        """Run ffmpeg over one key frame and return what it wrote."""
        try:
            process = await asyncio.create_subprocess_exec(
                self._ffmpeg_binary,
                *still_arguments(frame.codec),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError as exception:
            LOGGER.debug("Failed to start the still decoder: %s", exception)
            return None
        try:
            async with asyncio.timeout(_DECODE_TIMEOUT_SECONDS):
                image, _ = await process.communicate(frame.data)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
            return None
        return image or None
