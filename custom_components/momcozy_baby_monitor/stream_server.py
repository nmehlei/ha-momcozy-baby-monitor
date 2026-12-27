"""A loopback server that hands this camera to ffmpeg-based consumers as H.264."""

from __future__ import annotations

import asyncio
import contextlib
import secrets
from typing import TYPE_CHECKING, cast

from aiohttp import web

from .audio_encoder import MomcozyBabyMonitorAudioEncoder
from .const import LOGGER
from .mpegts_muxer import MomcozyBabyMonitorMpegTsMuxer

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from homeassistant.core import HomeAssistant
    from tuya_ipc_p2p_sdk import AudioFrame, CameraStream, VideoFrame

# The camera sends a couple of frames a second and a JPEG sequence carries no
# timestamps, so an encoder times the frames off its own assumed rate and
# stream time advances several times faster than the clock. Feeding the latest
# frame at a fixed cadence — repeating it whenever the camera goes quiet —
# gives the encoder presentation times that match the times frames really have.
OUTPUT_FRAME_RATE = 10
_FRAME_INTERVAL_SECONDS = 1 / OUTPUT_FRAME_RATE

# Keyframes every two seconds, so a consumer that joins mid-stream starts
# decoding quickly and Home Assistant can cut HLS segments.
_KEYFRAME_INTERVAL_SECONDS = 2

# How long a consumer waits for the first frame of a cold session before the
# server gives up on it.
_WARMUP_SECONDS = 45

# A camera starts sending audio a moment after its video, so a consumer that
# arrives with a cold session waits this long for audio to show up before the
# stream is declared to have none.
_AUDIO_WAIT_SECONDS = 2.5
_AUDIO_POLL_SECONDS = 0.05

# The stream opens with a key frame and the first encoded audio right behind
# it, so that whatever reads it finds both tracks at once. This is how long
# the opening waits for the encoder before going ahead with video alone.
_AUDIO_START_SECONDS = 1.5

_READ_CHUNK_BYTES = 65536
_SHUTDOWN_GRACE_SECONDS = 2


def encoder_arguments() -> list[str]:
    """
    Return the ffmpeg arguments that turn the JPEG sequence into MPEG-TS H.264.

    The device only ever produces MJPEG, and every consumer that matters —
    Home Assistant's own HLS pipeline, the HomeKit bridges — needs H.264:
    handing them MJPEG produces a playlist no browser decodes and an accessory
    with nothing to show. Quality per bit is traded for speed because this
    runs alongside everything else on the host.
    """
    return [
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "error",
        "-f",
        "mjpeg",
        "-framerate",
        str(OUTPUT_FRAME_RATE),
        "-i",
        "pipe:0",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-tune",
        "zerolatency",
        "-profile:v",
        "baseline",
        "-pix_fmt",
        "yuv420p",
        # The camera writes a JFIF density of 640x480 in "aspect ratio" units,
        # which decodes as a pixel aspect ratio of 4:3 — so a 640x480 frame
        # claims to be displayed at 16:9 and every player stretches it. The
        # pixels are square; the header is wrong. Declaring that here is what
        # keeps the picture 4:3, and snapshots never showed the fault because
        # an <img> ignores the field entirely.
        "-vf",
        "setsar=1",
        "-bf",
        "0",
        "-g",
        str(OUTPUT_FRAME_RATE * _KEYFRAME_INTERVAL_SECONDS),
        "-f",
        "mpegts",
        "pipe:1",
    ]


class MomcozyBabyMonitorStreamServer:
    """
    Serves each camera as H.264 over MPEG-TS on the loopback interface.

    Home Assistant's own consumers reach a camera through the entity, but
    anything built on ffmpeg — the ``stream`` integration, the HomeKit
    bridges — is a separate process that can only be handed a URL. This is
    that URL, and it transcodes because those consumers do not accept MJPEG.

    One encoder runs per connected consumer rather than one shared by all:
    at this camera's resolution and frame rate an encoder costs very little,
    and a consumer that joins late gets its own clean start instead of the
    middle of somebody else's stream.

    It listens on the loopback interface only, and each camera sits behind a
    path token minted per config entry, so the stream is not readable by
    anything that cannot already read this integration's memory.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        streams: dict[str, CameraStream],
        ffmpeg_binary: str,
        *,
        include_audio: bool = True,
    ) -> None:
        """Describe the streams to serve; no port is bound until one is asked for."""
        self._hass = hass
        self._streams = streams
        self._ffmpeg_binary = ffmpeg_binary
        self._include_audio = include_audio
        self._token = secrets.token_urlsafe(16)
        self._consumer_listeners: dict[str, Callable[[], None]] = {}
        self._runner: web.AppRunner | None = None
        self._port: int | None = None
        self._lock = asyncio.Lock()

    def add_consumer_listener(
        self, device_id: str, listener: Callable[[], None]
    ) -> Callable[[], None]:
        """
        Call ``listener`` whenever a consumer of one camera connects or leaves.

        A consumer brings a stopped session up, and whoever releases idle
        sessions has to hear about it. Returns what removes the listener.
        """
        self._consumer_listeners[device_id] = listener

        def remove() -> None:
            if self._consumer_listeners.get(device_id) is listener:
                del self._consumer_listeners[device_id]

        return remove

    def _notify_consumer(self, device_id: str) -> None:
        """Tell the camera's listener that a consumer came or went."""
        listener = self._consumer_listeners.get(device_id)
        if listener is not None:
            listener()

    async def async_url(self, device_id: str) -> str | None:
        """
        Return the URL one camera is served on, binding the port on first use.

        Nothing listens until an ffmpeg consumer actually asks for a source,
        so an installation whose cameras are only ever viewed through Home
        Assistant never opens a port at all.
        """
        if device_id not in self._streams:
            return None
        async with self._lock:
            if self._runner is None:
                await self._async_start()
        if self._port is None:
            return None
        return f"http://127.0.0.1:{self._port}/{self._token}/{device_id}"

    async def _async_start(self) -> None:
        """Bind an ephemeral loopback port and start serving."""
        application = web.Application()
        application.router.add_get("/{token}/{device_id}", self._async_serve)
        runner = web.AppRunner(application)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        self._runner = runner
        self._port = _bound_port(site)
        LOGGER.debug("Serving H.264 for ffmpeg consumers on 127.0.0.1:%s", self._port)

    async def async_stop(self) -> None:
        """Stop serving and release the port, if one was ever bound."""
        async with self._lock:
            runner = self._runner
            self._runner = None
            self._port = None
        if runner is not None:
            await runner.cleanup()

    async def _async_serve(self, request: web.Request) -> web.StreamResponse:
        """Encode one camera for as long as the consumer keeps reading."""
        if request.match_info["token"] != self._token:
            raise web.HTTPNotFound
        device_id = request.match_info["device_id"]
        stream = self._streams.get(device_id)
        if stream is None:
            raise web.HTTPNotFound

        self._notify_consumer(device_id)
        try:
            return await self._async_serve_stream(request, stream)
        finally:
            self._notify_consumer(device_id)

    async def _async_serve_stream(
        self, request: web.Request, stream: CameraStream
    ) -> web.StreamResponse:
        """Bring the session up if need be and serve what the camera sends."""
        if not stream.running:
            await stream.async_start()
        if await stream.async_wait_for_frame(_WARMUP_SECONDS) is None:
            if stream.last_keyframe is None:
                raise web.HTTPServiceUnavailable
            return await _async_serve_video(request, self._feed(stream))

        process = await asyncio.create_subprocess_exec(
            self._ffmpeg_binary,
            *encoder_arguments(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        response = web.StreamResponse(
            headers={"Content-Type": "video/mp2t", "Cache-Control": "no-cache"}
        )
        await response.prepare(request)

        feeder = asyncio.create_task(_async_feed_encoder(process, stream))
        try:
            await _async_forward_encoder(process, response)
        finally:
            feeder.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await feeder
            await _async_terminate(process)
        return response

    def _feed(self, stream: CameraStream) -> AsyncIterator[bytes]:
        """Return one camera's stream as MPEG-TS, with its audio when wanted."""
        if self._include_audio and hasattr(stream, "async_media_frames"):
            return _async_feed_media(stream, self._ffmpeg_binary)
        return _async_feed_video(stream)


async def _async_serve_video(
    request: web.Request, source: AsyncIterator[bytes]
) -> web.StreamResponse:
    """
    Pass an H.264 or H.265 camera's stream through, wrapped in MPEG-TS.

    Nothing is transcoded, so whether the picture shows is up to the viewer's
    decoder, which for H.265 not every browser has. The response ends with the
    session: the next one is a new stream, and a consumer that reconnects gets
    it from its first key frame.
    """
    response = web.StreamResponse(
        headers={"Content-Type": "video/mp2t", "Cache-Control": "no-cache"}
    )
    await response.prepare(request)
    with contextlib.suppress(
        TimeoutError, ConnectionResetError, ConnectionError, BrokenPipeError
    ):
        async with contextlib.aclosing(source) as packets_source:  # type: ignore[type-var]
            async for packets in packets_source:
                await response.write(packets)
    return response


async def _async_feed_video(stream: CameraStream) -> AsyncIterator[bytes]:
    """Yield one camera's video stream as MPEG-TS, until its session ends."""
    muxer: MomcozyBabyMonitorMpegTsMuxer | None = None
    async for frame in stream.async_video_frames():
        if muxer is None:
            muxer = MomcozyBabyMonitorMpegTsMuxer(frame.codec)
        yield muxer.mux(frame)


async def _async_wait_for_audio(stream: CameraStream) -> str | None:
    """
    Wait a moment for the session to show what audio the camera sends.

    Returns its codec, or ``None`` when there is no audio or none that can be
    encoded.
    """
    waited = 0.0
    while stream.audio_codec is None and waited < _AUDIO_WAIT_SECONDS:
        await asyncio.sleep(_AUDIO_POLL_SECONDS)
        waited += _AUDIO_POLL_SECONDS
    codec = stream.audio_codec
    return codec if MomcozyBabyMonitorAudioEncoder.supports(codec) else None


async def _async_feed_media(
    stream: CameraStream, ffmpeg_binary: str
) -> AsyncIterator[bytes]:
    """
    Yield one camera's video and audio as MPEG-TS, until its session ends.

    A camera that sends no audio, or audio that cannot be encoded, is served
    video-only.
    """
    codec = await _async_wait_for_audio(stream)
    sample_rate = stream.audio_sample_rate
    if codec is None or not sample_rate:
        async for packets in _async_feed_video(stream):
            yield packets
        return

    encoder = MomcozyBabyMonitorAudioEncoder(ffmpeg_binary, codec, sample_rate)
    await encoder.async_start()
    packer = _MediaPacker(encoder)
    try:
        async for frame in stream.async_media_frames():
            packets = packer.push(frame)
            if packets:
                yield packets
    finally:
        await encoder.async_close()


class _MediaPacker:
    """
    Interleaves one consumer's video with the audio its encoder hands back.

    The video is only wrapped; the audio goes through the encoder, which
    returns its frames a moment later. The stream is opened once the first of
    them is there — key frame, then audio, then the rest of the video that was
    held meanwhile — so a reader that probes the start of the stream finds
    both tracks. An encoder that produces nothing in time leaves the stream
    video-only rather than holding the picture back.
    """

    def __init__(self, encoder: MomcozyBabyMonitorAudioEncoder) -> None:
        """Start holding video until the encoder has produced audio."""
        self._encoder = encoder
        self._deadline = asyncio.get_running_loop().time() + _AUDIO_START_SECONDS
        self._muxer: MomcozyBabyMonitorMpegTsMuxer | None = None
        self._held: list[VideoFrame] = []
        self._encoded: list[tuple[int, bytes]] = []

    def push(self, frame: VideoFrame | AudioFrame) -> bytes:
        """Take one frame from the camera and return the packets now ready."""
        video: VideoFrame | None = None
        if _is_audio(frame):
            self._encoder.write(cast("AudioFrame", frame))
        else:
            video = cast("VideoFrame", frame)
        self._encoded += self._encoder.take()
        muxer = self._muxer
        if muxer is None:
            return self._open(video)
        packets = bytearray()
        if video is not None:
            packets += muxer.mux(video)
        packets += self._mux_audio(muxer)
        return bytes(packets)

    def _open(self, video: VideoFrame | None) -> bytes:
        """Open the stream if it can be opened yet, and return its first packets."""
        if video is not None:
            self._held.append(video)
        waiting = asyncio.get_running_loop().time() < self._deadline
        if not self._held or (not self._encoded and waiting):
            return b""
        if not self._encoded:
            LOGGER.debug("No audio was encoded in time; streaming video only")
        muxer = MomcozyBabyMonitorMpegTsMuxer(
            self._held[0].codec, audio=bool(self._encoded)
        )
        self._muxer = muxer
        packets = bytearray(muxer.mux(self._held[0]))
        packets += self._mux_audio(muxer)
        for later in self._held[1:]:
            packets += muxer.mux(later)
        self._held.clear()
        return bytes(packets)

    def _mux_audio(self, muxer: MomcozyBabyMonitorMpegTsMuxer) -> bytes:
        """Wrap the audio frames encoded so far."""
        packets = bytearray()
        for timestamp_ms, data in self._encoded:
            packets += muxer.mux_audio(timestamp_ms, data)
        self._encoded.clear()
        return bytes(packets)


def _is_audio(frame: VideoFrame | AudioFrame) -> bool:
    """Tell an audio frame from a video frame by what only audio has."""
    return hasattr(frame, "sample_rate")


async def _async_feed_encoder(
    process: asyncio.subprocess.Process, stream: CameraStream
) -> None:
    """Write the latest frame to the encoder at a steady cadence."""
    stdin = process.stdin
    if stdin is None:
        return
    with contextlib.suppress(
        BrokenPipeError, ConnectionResetError, asyncio.IncompleteReadError
    ):
        while True:
            frame = stream.last_frame
            if frame is not None:
                stdin.write(frame)
                await stdin.drain()
            await asyncio.sleep(_FRAME_INTERVAL_SECONDS)


async def _async_forward_encoder(
    process: asyncio.subprocess.Process, response: web.StreamResponse
) -> None:
    """Copy the encoder's output to the consumer until either side goes away."""
    stdout = process.stdout
    if stdout is None:
        return
    with contextlib.suppress(
        TimeoutError, ConnectionResetError, ConnectionError, BrokenPipeError
    ):
        while chunk := await stdout.read(_READ_CHUNK_BYTES):
            await response.write(chunk)


async def _async_terminate(process: asyncio.subprocess.Process) -> None:
    """Stop one encoder, killing it if it does not go quietly."""
    if process.returncode is not None:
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


def _bound_port(site: web.TCPSite) -> int | None:
    """Read back the ephemeral port aiohttp actually bound."""
    name = site.name
    _, _, port = name.rpartition(":")
    return int(port) if port.isdigit() else None
