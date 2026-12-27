from __future__ import annotations

from custom_components.momcozy_baby_monitor.still_decoder import (
    MomcozyBabyMonitorStillDecoder,
    still_arguments,
)
from tests.doubles import DEVICE_ID, video_frame


def _script(tmp_path, body: str) -> str:
    path = tmp_path / "fake-ffmpeg"
    path.write_text("#!/usr/bin/env python3\n" + body)
    path.chmod(0o755)
    return str(path)


COUNTING_DECODER = """
import pathlib, sys
data = sys.stdin.buffer.read()
log = pathlib.Path(__file__ + ".runs")
log.write_text(log.read_text() + "x" if log.exists() else "x")
sys.stdout.buffer.write(b"\\xff\\xd8still-of-" + data[4:12])
"""


async def test_a_key_frame_is_decoded_once_and_then_served_from_the_cache(tmp_path):
    binary = _script(tmp_path, COUNTING_DECODER)
    decoder = MomcozyBabyMonitorStillDecoder(binary)
    assert decoder.cached(DEVICE_ID) is None

    first = video_frame(1, keyframe=True)
    image = await decoder.async_decode(DEVICE_ID, first)
    assert image == b"\xff\xd8still-of-frame-1-"
    assert await decoder.async_decode(DEVICE_ID, first) == image
    assert decoder.cached(DEVICE_ID) == image
    assert (tmp_path / "fake-ffmpeg.runs").read_text() == "x"

    second = video_frame(2, keyframe=True)
    assert await decoder.async_decode(DEVICE_ID, second) == b"\xff\xd8still-of-frame-2-"
    assert (tmp_path / "fake-ffmpeg.runs").read_text() == "xx"


async def test_a_decoder_that_writes_nothing_yields_no_still(tmp_path):
    binary = _script(tmp_path, "import sys\nsys.stdin.buffer.read()\n")
    decoder = MomcozyBabyMonitorStillDecoder(binary)
    assert await decoder.async_decode(DEVICE_ID, video_frame(1, keyframe=True)) is None
    assert decoder.cached(DEVICE_ID) is None


async def test_a_decoder_that_cannot_be_started_yields_no_still(tmp_path):
    decoder = MomcozyBabyMonitorStillDecoder(str(tmp_path / "not-installed"))
    assert await decoder.async_decode(DEVICE_ID, video_frame(1, keyframe=True)) is None


async def test_a_decoder_that_hangs_is_killed(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "custom_components.momcozy_baby_monitor.still_decoder._DECODE_TIMEOUT_SECONDS",
        0.2,
    )
    binary = _script(tmp_path, "import time\ntime.sleep(60)\n")
    decoder = MomcozyBabyMonitorStillDecoder(binary)
    assert await decoder.async_decode(DEVICE_ID, video_frame(1, keyframe=True)) is None


def test_the_decoder_reads_the_codec_it_is_given_and_writes_one_jpeg():
    for codec, demuxer in (("h264", "h264"), ("h265", "hevc")):
        arguments = still_arguments(codec)
        assert arguments[arguments.index("-f") + 1] == demuxer
        assert arguments[arguments.index("-i") + 1] == "pipe:0"
        assert arguments[arguments.index("-frames:v") + 1] == "1"
        assert arguments[-2:] == ["mjpeg", "pipe:1"]
