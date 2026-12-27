from __future__ import annotations

import asyncio
import copy
import os
from pathlib import Path

import aiohttp
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.momcozy_baby_monitor.const import (
    CONF_INCLUDE_AUDIO,
    DOMAIN,
)
from custom_components.momcozy_baby_monitor.stream_server import (
    OUTPUT_FRAME_RATE,
    encoder_arguments,
)
from tests.doubles import (
    DEVICE_ID,
    ENTRY_DATA,
    JPEG,
    audio_frame,
    deliver_media,
    video_frame,
)


async def _read_encoded(
    url: str, wanted_bytes: int, deadline_seconds: float = 30.0
) -> bytes:
    """Read from the loopback server until the encoder has produced enough output."""
    collected = bytearray()
    async with aiohttp.ClientSession() as session, session.get(url) as response:
        assert response.status == 200
        assert response.headers["Content-Type"] == "video/mp2t"
        async with asyncio.timeout(deadline_seconds):
            while len(collected) < wanted_bytes:
                chunk = await response.content.read(4096)
                if not chunk:
                    break
                collected += chunk
    return bytes(collected)


async def test_the_server_publishes_a_url_per_camera(
    hass, setup_integration, stream_server, socket_enabled
):
    url = await stream_server.async_url(DEVICE_ID)
    assert url is not None
    assert url.startswith("http://127.0.0.1:")
    assert DEVICE_ID in url


async def test_an_unknown_camera_has_no_url(hass, setup_integration, stream_server):
    assert await stream_server.async_url("not-a-camera") is None


async def test_the_encoded_stream_reaches_the_consumer(
    hass, setup_integration, stream_server, socket_enabled, camera_stream
):
    camera_stream.deliver(JPEG)
    body = await _read_encoded(await stream_server.async_url(DEVICE_ID), 1880)
    assert body[0] == 0x47, "MPEG-TS packets start with the sync byte"


async def test_the_encoder_is_reaped_when_the_consumer_leaves(
    hass, setup_integration, stream_server, socket_enabled, camera_stream, fake_encoder
):
    camera_stream.deliver(JPEG)
    await _read_encoded(await stream_server.async_url(DEVICE_ID), 1880)

    pid_file = Path(str(fake_encoder) + ".pid")
    pid = int(pid_file.read_text())
    async with asyncio.timeout(10):
        while _is_alive(pid):
            await asyncio.sleep(0.1)


def _is_alive(pid: int) -> bool:
    """Whether a process is still around, reaped children included."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError, PermissionError:
        return False
    return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"


def test_the_encoder_produces_h264_over_mpeg_ts_at_a_fixed_rate():
    arguments = encoder_arguments()
    assert arguments[arguments.index("-c:v") + 1] == "libx264"
    assert arguments[arguments.index("-f", arguments.index("-c:v")) + 1] == "mpegts"
    assert arguments[arguments.index("-framerate") + 1] == str(OUTPUT_FRAME_RATE)
    # A JPEG sequence carries no timestamps, so the declared input rate is
    # what keeps stream time running at the speed of the clock.
    assert arguments[arguments.index("-f") + 1] == "mjpeg"
    assert arguments[arguments.index("-i") + 1] == "pipe:0"
    # The camera declares a 4:3 pixel aspect ratio in its JPEG headers, which
    # would have every player stretch a 640x480 frame to 16:9.
    assert arguments[arguments.index("-vf") + 1] == "setsar=1"


async def test_a_wrong_token_is_not_served(
    hass, setup_integration, stream_server, socket_enabled
):
    url = await stream_server.async_url(DEVICE_ID)
    wrong = url.rsplit("/", 2)[0] + f"/not-the-token/{DEVICE_ID}"
    async with aiohttp.ClientSession() as session, session.get(wrong) as response:
        assert response.status == 404


async def test_an_unknown_path_is_not_served(
    hass, setup_integration, stream_server, socket_enabled
):
    url = await stream_server.async_url(DEVICE_ID)
    unknown = url.rsplit("/", 1)[0] + "/not-a-camera"
    async with aiohttp.ClientSession() as session, session.get(unknown) as response:
        assert response.status == 404


async def test_a_camera_that_never_produces_a_frame_is_refused(
    hass, setup_integration, stream_server, socket_enabled, camera_stream, monkeypatch
):
    monkeypatch.setattr(
        "custom_components.momcozy_baby_monitor.stream_server._WARMUP_SECONDS", 0.05
    )

    async def never(_timeout):
        return None

    camera_stream.async_wait_for_frame = never
    async with (
        aiohttp.ClientSession() as session,
        session.get(await stream_server.async_url(DEVICE_ID)) as response,
    ):
        assert response.status == 503


async def test_a_request_brings_a_stopped_session_up(
    hass, setup_integration, stream_server, socket_enabled, camera_stream
):
    await camera_stream.async_stop()
    camera_stream.deliver(JPEG)
    await _read_encoded(await stream_server.async_url(DEVICE_ID), 188)
    assert camera_stream.running is True


async def test_stopping_the_server_releases_the_port(
    hass, setup_integration, stream_server, socket_enabled
):
    url = await stream_server.async_url(DEVICE_ID)
    await stream_server.async_stop()
    with pytest.raises(aiohttp.ClientError):
        async with (
            aiohttp.ClientSession() as session,
            session.get(url, timeout=aiohttp.ClientTimeout(total=5)),
        ):
            pass


async def test_nothing_binds_a_port_until_a_url_is_asked_for(
    hass, setup_integration, stream_server
):
    # The socket guard of the test harness is the assertion: this test does
    # not lift it, so a server that bound eagerly would fail here.
    assert stream_server._runner is None
    assert await stream_server.async_url("not-a-camera") is None
    assert stream_server._runner is None


async def _read_all(url: str, deadline_seconds: float = 30.0) -> bytes:
    """Read a stream the server ends by itself."""
    async with aiohttp.ClientSession() as session, session.get(url) as response:
        assert response.status == 200
        assert response.headers["Content-Type"] == "video/mp2t"
        async with asyncio.timeout(deadline_seconds):
            return await response.read()


async def test_an_h264_camera_is_passed_through_without_an_encoder(
    hass, setup_integration, stream_server, socket_enabled, camera_stream, fake_encoder
):
    camera_stream.deliver_video(
        video_frame(0, codec="h264", keyframe=True), video_frame(1, codec="h264")
    )
    body = await _read_all(await stream_server.async_url(DEVICE_ID))
    assert len(body) % 188 == 0
    assert body[0] == 0x47
    assert b"frame-0-" in body
    assert b"frame-1-" in body
    assert not Path(str(fake_encoder) + ".pid").exists()


async def test_an_h265_camera_is_passed_through_without_an_encoder(
    hass, setup_integration, stream_server, socket_enabled, camera_stream, fake_encoder
):
    camera_stream.deliver_video(video_frame(0, keyframe=True), video_frame(1))
    body = await _read_all(await stream_server.async_url(DEVICE_ID))
    assert len(body) % 188 == 0
    assert b"frame-0-" in body
    assert b"frame-1-" in body
    assert not Path(str(fake_encoder) + ".pid").exists()


async def test_a_video_camera_whose_key_frame_is_gone_is_refused(
    hass, setup_integration, stream_server, socket_enabled, camera_stream
):
    calls = 0

    async def no_image(_timeout):
        nonlocal calls
        calls += 1

    camera_stream.async_wait_for_frame = no_image
    async with (
        aiohttp.ClientSession() as session,
        session.get(await stream_server.async_url(DEVICE_ID)) as response,
    ):
        assert response.status == 503
    assert calls == 1


AUDIO_PID = 0x0101


def _pids(body: bytes) -> list[int]:
    assert len(body) % 188 == 0
    return [
        ((body[index + 1] & 0x1F) << 8) | body[index + 2]
        for index in range(0, len(body), 188)
    ]


def _h264_with_audio() -> list:
    return [
        video_frame(0, codec="h264", keyframe=True),
        video_frame(1, codec="h264"),
        audio_frame(0),
        audio_frame(1),
        video_frame(2, codec="h264"),
        audio_frame(2),
        video_frame(3, codec="h264"),
    ]


async def test_a_camera_with_a_microphone_is_served_with_an_audio_track(
    hass, setup_integration, stream_server, socket_enabled, camera_stream, fake_encoder
):
    deliver_media(camera_stream, *_h264_with_audio())
    body = await _read_all(await stream_server.async_url(DEVICE_ID))
    pids = _pids(body)
    assert AUDIO_PID in pids
    assert b"aac" in body
    for index in range(4):
        assert f"frame-{index}-".encode() in body
    # The stream opens with the tables and the key frame, and the audio is
    # interleaved with the video rather than left to the end.
    assert pids[:2] == [0x0000, 0x1000]
    assert body.index(b"frame-0-") < body.index(b"aac") < body.index(b"frame-3-")
    assert not Path(str(fake_encoder) + ".pid").exists(), "the video is not encoded"

    pid = int(Path(str(fake_encoder) + ".audio.pid").read_text())
    async with asyncio.timeout(10):
        while _is_alive(pid):
            await asyncio.sleep(0.1)


async def test_an_h265_camera_with_a_microphone_is_passed_through_with_its_audio(
    hass, setup_integration, stream_server, socket_enabled, camera_stream, fake_encoder
):
    deliver_media(
        camera_stream,
        video_frame(0, keyframe=True),
        audio_frame(0),
        audio_frame(1),
        video_frame(1),
    )
    body = await _read_all(await stream_server.async_url(DEVICE_ID))
    assert body[0] == 0x47
    assert b"frame-0-" in body
    assert Path(str(fake_encoder) + ".audio.pid").exists()
    assert not Path(str(fake_encoder) + ".pid").exists()


async def test_audio_can_be_turned_off(
    hass,
    mock_api_client,
    streams,
    enable_custom_integrations,
    socket_enabled,
    fake_encoder,
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=copy.deepcopy(ENTRY_DATA),
        options={CONF_INCLUDE_AUDIO: False},
        unique_id="user_example_com",
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    deliver_media(streams[DEVICE_ID], *_h264_with_audio())
    body = await _read_all(await entry.runtime_data.stream_server.async_url(DEVICE_ID))
    assert AUDIO_PID not in _pids(body)
    assert b"frame-3-" in body
    assert not Path(str(fake_encoder) + ".audio.pid").exists()


async def test_a_camera_that_sends_no_audio_is_served_video_only(
    hass,
    setup_integration,
    stream_server,
    socket_enabled,
    camera_stream,
    fake_encoder,
    monkeypatch,
):
    monkeypatch.setattr(
        "custom_components.momcozy_baby_monitor.stream_server._AUDIO_WAIT_SECONDS", 0.1
    )
    deliver_media(
        camera_stream,
        video_frame(0, codec="h264", keyframe=True),
        video_frame(1, codec="h264"),
    )
    body = await _read_all(await stream_server.async_url(DEVICE_ID))
    assert AUDIO_PID not in _pids(body)
    assert b"frame-1-" in body
    assert not Path(str(fake_encoder) + ".audio.pid").exists()


async def test_audio_in_an_encoding_that_cannot_be_encoded_is_left_out(
    hass, setup_integration, stream_server, socket_enabled, camera_stream, fake_encoder
):
    deliver_media(
        camera_stream,
        video_frame(0, codec="h264", keyframe=True),
        audio_frame(0, codec="opus"),
        video_frame(1, codec="h264"),
    )
    body = await _read_all(await stream_server.async_url(DEVICE_ID))
    assert AUDIO_PID not in _pids(body)
    assert not Path(str(fake_encoder) + ".audio.pid").exists()


async def test_an_encoder_that_is_too_slow_does_not_hold_the_video_back(
    hass,
    setup_integration,
    stream_server,
    socket_enabled,
    camera_stream,
    fake_encoder,
    monkeypatch,
):
    monkeypatch.setattr(
        "custom_components.momcozy_baby_monitor.stream_server._AUDIO_START_SECONDS", 0
    )
    deliver_media(
        camera_stream,
        video_frame(0, codec="h264", keyframe=True),
        video_frame(1, codec="h264"),
        audio_frame(0),
        video_frame(2, codec="h264"),
        interval_seconds=0,
    )
    body = await _read_all(await stream_server.async_url(DEVICE_ID))
    assert AUDIO_PID not in _pids(body)
    assert b"frame-2-" in body
