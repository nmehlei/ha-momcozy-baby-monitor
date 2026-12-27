"""Camera platform for momcozy_baby_monitor."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

from aiohttp import web
from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.helpers.event import async_call_later

from .const import (
    CONF_KEEP_CONNECTED,
    CONF_WAKE_ON_SNAPSHOT,
    DEFAULT_KEEP_CONNECTED,
    DEFAULT_WAKE_ON_SNAPSHOT,
    IDLE_SHUTDOWN_SECONDS,
    LOGGER,
    MJPEG_BOUNDARY,
    MJPEG_WARMUP_SECONDS,
    SNAPSHOT_WARMUP_SECONDS,
)
from .entity import MomcozyBabyMonitorEntity

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback
    from tuya_ipc_p2p_sdk import CameraStream

    from .coordinator import MomcozyBabyMonitorDataUpdateCoordinator
    from .data import MomcozyBabyMonitorCameraConfig, MomcozyBabyMonitorConfigEntry

_PART_HEADER = (
    f"--{MJPEG_BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n"
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 -- part of the signature Home Assistant calls
    entry: MomcozyBabyMonitorConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one camera entity per configured camera."""
    cameras: list[MomcozyBabyMonitorCameraConfig] = list(entry.data["cameras"])
    async_add_entities(
        MomcozyBabyMonitorCamera(
            coordinator=entry.runtime_data.coordinator,
            device_id=camera["device_id"],
            fallback_name=camera["name"],
        )
        for camera in cameras
    )


class MomcozyBabyMonitorCamera(MomcozyBabyMonitorEntity, Camera):
    """
    One Tuya IPC camera, served as MJPEG and JPEG snapshots.

    The device speaks MJPEG and nothing else. This entity serves it directly
    as multipart MJPEG, and additionally publishes a loopback URL as its
    stream source, because every ffmpeg-based consumer — the HomeKit bridges
    above all — is a separate process that can only be handed a URL, and
    refuses a camera that offers none.

    A camera that sends H.264 or H.265 instead has that stream passed through
    as its stream source; snapshots are cut from its key frames, and the MJPEG
    endpoint shows one picture per key frame.
    """

    _attr_name = None
    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(
        self,
        coordinator: MomcozyBabyMonitorDataUpdateCoordinator,
        device_id: str,
        fallback_name: str,
    ) -> None:
        """Bind the entity to one camera and arm its on-demand bookkeeping."""
        MomcozyBabyMonitorEntity.__init__(self, coordinator, device_id, fallback_name)
        Camera.__init__(self)
        self._cancel_idle_shutdown: Callable[[], None] | None = None

    @property
    def unique_id(self) -> str:
        """Return a unique id derived from the Tuya device id."""
        return f"{self._device_id}_camera"

    @property
    def keep_connected(self) -> bool:
        """
        Whether the session is held open rather than brought up on demand.

        These cameras serve one client at a time, so holding the session means
        the vendor app cannot connect while Home Assistant is set up.
        """
        options = self.coordinator.config_entry.options
        value = options.get(CONF_KEEP_CONNECTED, DEFAULT_KEEP_CONNECTED)
        return bool(value)

    @property
    def is_streaming(self) -> bool:
        """Whether frames are currently arriving from this camera."""
        return self.camera_stream.streaming

    @property
    def wake_on_snapshot(self) -> bool:
        """Whether a snapshot request may bring up a cold camera session."""
        value = self.coordinator.config_entry.options.get(
            CONF_WAKE_ON_SNAPSHOT, DEFAULT_WAKE_ON_SNAPSHOT
        )
        return bool(value)

    @property
    def is_on(self) -> bool:
        """Whether the camera is enabled; it has no power control of its own."""
        return True

    async def stream_source(self) -> str | None:
        """
        Return the loopback URL an ffmpeg consumer can open.

        Asking for the URL does not bring the session up. Home Assistant asks
        for it without anybody watching, when it starts and whenever it works
        out how a camera can be shown, and a session brought up for that takes
        the camera away from the vendor app for nothing. The session comes up
        when a consumer opens the URL.
        """
        return await self.coordinator.config_entry.runtime_data.stream_server.async_url(
            self._device_id
        )

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """
        Return the most recent JPEG the camera produced.

        Dashboard thumbnails are requested automatically, so they return the
        cached frame without taking the camera away from the vendor app. A
        user can opt into waking a cold session for snapshots.
        """
        del width, height
        stream = self.camera_stream
        if stream.last_frame is not None:
            return stream.last_frame
        if stream.last_keyframe is not None:
            return await self._async_still(stream)
        if not stream.running and not self.wake_on_snapshot:
            return None
        await self._async_ensure_streaming()
        self._schedule_idle_shutdown()
        frame = await stream.async_wait_for_frame(SNAPSHOT_WARMUP_SECONDS)
        if frame is not None:
            return frame
        return await self._async_still(stream)

    async def _async_still(self, stream: CameraStream) -> bytes | None:
        """Return a JPEG of the most recent key frame of a video stream."""
        keyframe = stream.last_keyframe
        if keyframe is None:
            return None
        decoder = self.coordinator.config_entry.runtime_data.still_decoder
        return await decoder.async_decode(self._device_id, keyframe)

    async def _async_stills(self, stream: CameraStream) -> AsyncIterator[bytes]:
        """Yield a JPEG for every key frame of a video stream, until it ends."""
        async for frame in stream.async_video_frames():
            if not frame.keyframe:
                continue
            still = await self._async_still(stream)
            if still is not None:
                yield still

    async def _async_mjpeg_frames(self) -> AsyncIterator[bytes]:
        """Yield the images the MJPEG endpoint writes, whatever the camera sends."""
        stream = self.camera_stream
        if stream.last_frame is None:
            await stream.async_wait_for_frame(MJPEG_WARMUP_SECONDS)
        frames = (
            self._async_stills(stream)
            if stream.last_frame is None and stream.last_keyframe is not None
            else stream.async_frames()
        )
        async for frame in frames:
            yield frame

    async def handle_async_mjpeg_stream(
        self, request: web.Request
    ) -> web.StreamResponse:
        """
        Serve the camera as multipart MJPEG, pushed as the frames arrive.

        Frames are written as the device produces them rather than polled at a
        fixed rate, so a viewer sees every frame this camera sends and nothing
        is duplicated in between.
        """
        await self._async_ensure_streaming()
        response = web.StreamResponse(
            headers={
                "Content-Type": f"multipart/x-mixed-replace; boundary={MJPEG_BOUNDARY}",
                "Cache-Control": "no-cache",
            }
        )
        await response.prepare(request)
        try:
            async for frame in self._async_mjpeg_frames():
                await response.write((_PART_HEADER % len(frame)).encode())
                await response.write(frame)
                await response.write(b"\r\n")
        except TimeoutError, ConnectionResetError, ConnectionError:
            LOGGER.debug("An MJPEG viewer of %s went away", self._device_id)
        except asyncio.CancelledError:
            raise
        finally:
            self._schedule_idle_shutdown()
        return response

    async def async_added_to_hass(self) -> None:
        """Start reporting the stream's state, and hold it open if asked to."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.camera_stream.add_state_listener(self._on_stream_state)
        )
        self.async_on_remove(
            self.coordinator.config_entry.runtime_data.stream_server.add_consumer_listener(
                self._device_id, self._on_stream_consumer
            )
        )
        if self.keep_connected:
            await self.camera_stream.async_start()

    async def async_will_remove_from_hass(self) -> None:
        """Drop any pending idle shutdown; the entry teardown stops the stream."""
        self._cancel_pending_idle_shutdown()
        await super().async_will_remove_from_hass()

    def _on_stream_consumer(self) -> None:
        """
        Start the idle countdown over when a stream consumer comes or goes.

        A consumer that opens the stream URL brings the session up by itself,
        so this is what makes sure that session is released again.
        """
        self._schedule_idle_shutdown()

    def _on_stream_state(self) -> None:
        """Write the new state whenever the stream reports a change."""
        self.async_write_ha_state()

    async def _async_ensure_streaming(self) -> None:
        """Bring the session up if it is not already running."""
        self._cancel_pending_idle_shutdown()
        if not self.camera_stream.running:
            LOGGER.debug("Bringing up the session for %s on demand", self._device_id)
            await self.camera_stream.async_start()

    def _schedule_idle_shutdown(self) -> None:
        """
        Release the camera once nothing is watching it.

        A viewer still reading the MJPEG stream keeps the session alive; the
        check runs again while one is connected.
        """
        if self.keep_connected:
            return
        self._cancel_pending_idle_shutdown()
        self._cancel_idle_shutdown = async_call_later(
            self.hass, IDLE_SHUTDOWN_SECONDS, self._on_idle_deadline
        )

    def _cancel_pending_idle_shutdown(self) -> None:
        """Drop a scheduled shutdown, if one is armed."""
        cancel = self._cancel_idle_shutdown
        self._cancel_idle_shutdown = None
        if cancel is not None:
            cancel()

    async def _on_idle_deadline(self, _now: object) -> None:
        """Stop the stream, unless somebody is still watching it."""
        self._cancel_idle_shutdown = None
        if self.camera_stream.viewer_count:
            self._schedule_idle_shutdown()
            return
        LOGGER.debug("No viewers left; releasing the session for %s", self._device_id)
        with contextlib.suppress(Exception):
            await self.camera_stream.async_stop()
