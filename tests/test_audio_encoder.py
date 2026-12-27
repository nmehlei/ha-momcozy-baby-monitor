from __future__ import annotations

import asyncio
from pathlib import Path

from custom_components.momcozy_baby_monitor.audio_encoder import (
    MomcozyBabyMonitorAudioEncoder,
    _split_adts,
    audio_encoder_arguments,
)
from tests.doubles import FakeAudioFrame, audio_frame

BASE_MS = 1_700_000_000_000


def adts(payload: bytes) -> bytes:
    size = 7 + len(payload)
    return (
        bytes(
            [
                0xFF,
                0xF1,
                0x60,
                0x40 | (size >> 11),
                (size >> 3) & 0xFF,
                ((size & 7) << 5) | 0x1F,
                0xFC,
            ]
        )
        + payload
    )


async def _take(encoder, wanted: int) -> list[tuple[int, bytes]]:
    frames: list[tuple[int, bytes]] = []
    async with asyncio.timeout(10):
        while len(frames) < wanted:
            frames += encoder.take()
            await asyncio.sleep(0.01)
    return frames


def _bytes_read(frames: list[tuple[int, bytes]]) -> int:
    return sum(int.from_bytes(frame[7:11], "big") for _, frame in frames)


def test_the_encoder_reads_raw_g711_and_writes_adts_aac():
    arguments = audio_encoder_arguments("pcm_alaw", 16000)
    assert arguments[arguments.index("-f") + 1] == "alaw"
    assert arguments[arguments.index("-ar") + 1] == "16000"
    assert arguments[arguments.index("-ac") + 1] == "1"
    assert arguments[arguments.index("-c:a") + 1] == "aac"
    assert arguments[-3:] == ["-f", "adts", "pipe:1"]
    # Raw samples need no probing, and probing would hold the sound back.
    assert arguments[arguments.index("-analyzeduration") + 1] == "0"
    mulaw = audio_encoder_arguments("pcm_mulaw", 8000)
    assert mulaw[mulaw.index("-f") + 1] == "mulaw"


def test_only_g711_can_be_encoded():
    assert MomcozyBabyMonitorAudioEncoder.supports("pcm_alaw") is True
    assert MomcozyBabyMonitorAudioEncoder.supports("pcm_mulaw") is True
    assert MomcozyBabyMonitorAudioEncoder.supports("opus") is False
    assert MomcozyBabyMonitorAudioEncoder.supports(None) is False


def test_whole_frames_are_cut_off_the_front_of_the_output():
    first, second = adts(b"one"), adts(b"second")
    buffer = bytearray(first + second[:5])
    assert _split_adts(buffer) == [first]
    buffer += second[5:]
    assert _split_adts(buffer) == [second]
    assert not buffer


def test_bytes_that_are_not_a_frame_are_skipped():
    frame = adts(b"payload")
    impossible = bytes([0xFF, 0xF1, 0x60, 0x40, 0x00, 0x1F, 0xFC])
    buffer = bytearray(b"\x00\x47" + impossible + frame)
    assert _split_adts(buffer) == [frame]


async def test_frames_are_timed_by_counting_samples_from_the_first_capture_time(
    fake_encoder,
):
    encoder = MomcozyBabyMonitorAudioEncoder(str(fake_encoder), "pcm_alaw", 16000)
    await encoder.async_start()
    encoder.write(audio_frame(0))
    first = await _take(encoder, 1)
    encoder.write(audio_frame(1))
    second = await _take(encoder, 1)
    encoder.write(audio_frame(2))
    third = await _take(encoder, 1)
    # The first frame an AAC encoder writes is its lead-in, one frame ahead
    # of the first sample; every frame after it is 1024 samples further on.
    assert first[0][0] == BASE_MS - 64
    assert second[0][0] == BASE_MS
    assert third[0][0] == BASE_MS + 64
    assert _bytes_read(first + second + third) == 3 * 256
    await encoder.async_close()


async def test_missing_audio_is_replaced_by_silence_of_the_same_length(fake_encoder):
    encoder = MomcozyBabyMonitorAudioEncoder(str(fake_encoder), "pcm_alaw", 16000)
    await encoder.async_start()
    encoder.write(audio_frame(0))
    frames = await _take(encoder, 1)
    # The second packet arrives stamped half a second after the first ended.
    encoder.write(FakeAudioFrame(data=bytes(256), timestamp_ms=BASE_MS + 16 + 500))
    frames += await _take(encoder, 1)
    assert _bytes_read(frames) == 256 + 500 * 16 + 256
    await encoder.async_close()


async def test_a_gap_too_long_to_fill_moves_the_clock_instead(fake_encoder):
    encoder = MomcozyBabyMonitorAudioEncoder(str(fake_encoder), "pcm_mulaw", 8000)
    await encoder.async_start()
    encoder.write(FakeAudioFrame(bytes(160), BASE_MS, "pcm_mulaw", 8000))
    frames = await _take(encoder, 1)
    encoder.write(FakeAudioFrame(bytes(160), BASE_MS + 20 + 60_000, "pcm_mulaw", 8000))
    frames += await _take(encoder, 1)
    assert _bytes_read(frames) == 160 + 2000 * 8 + 160
    # Frame 1 would have been stamped BASE_MS; the origin moved by the 58
    # seconds that were skipped rather than filled.
    assert frames[1][0] == BASE_MS + 58_000
    await encoder.async_close()


async def test_audio_that_runs_ahead_of_its_clock_or_changes_format_is_dropped(
    fake_encoder,
):
    encoder = MomcozyBabyMonitorAudioEncoder(str(fake_encoder), "pcm_alaw", 16000)
    await encoder.async_start()
    encoder.write(FakeAudioFrame(bytes(16000), BASE_MS))
    frames = await _take(encoder, 1)
    encoder.write(FakeAudioFrame(bytes(256), BASE_MS + 100))
    encoder.write(FakeAudioFrame(bytes(256), BASE_MS + 1000, codec="pcm_mulaw"))
    encoder.write(FakeAudioFrame(bytes(256), BASE_MS + 1000, sample_rate=8000))
    encoder.write(FakeAudioFrame(bytes(256), BASE_MS + 1000))
    frames += await _take(encoder, 1)
    assert _bytes_read(frames) == 16000 + 256
    await encoder.async_close()


async def test_closing_reaps_the_process_and_later_writes_are_ignored(fake_encoder):
    encoder = MomcozyBabyMonitorAudioEncoder(str(fake_encoder), "pcm_alaw", 16000)
    encoder.write(audio_frame(0))
    await encoder.async_close()
    await encoder.async_start()
    encoder.write(audio_frame(0))
    await _take(encoder, 1)
    pid = int(Path(str(fake_encoder) + ".audio.pid").read_text())
    await encoder.async_close()
    encoder.write(audio_frame(1))
    assert encoder.take() == []
    assert not Path(f"/proc/{pid}").exists()
    await encoder.async_close()


async def test_an_encoder_that_ignores_the_request_to_stop_is_killed(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "custom_components.momcozy_baby_monitor.audio_encoder._SHUTDOWN_GRACE_SECONDS",
        0.2,
    )
    stubborn = tmp_path / "stubborn"
    stubborn.write_text(
        "#!/usr/bin/env python3\n"
        "import signal, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "sys.stdout.buffer.write(bytes([255, 241, 96, 64, 1, 31, 252]) + b'x')\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(60)\n"
    )
    stubborn.chmod(0o755)
    encoder = MomcozyBabyMonitorAudioEncoder(str(stubborn), "pcm_alaw", 16000)
    await encoder.async_start()
    process = encoder._process
    # Its first frame shows that the handler ignoring the signal is in place.
    await _take(encoder, 1)
    await encoder.async_close()
    assert process.returncode is not None
