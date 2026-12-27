from __future__ import annotations

import pytest

from custom_components.momcozy_baby_monitor.mpegts_muxer import (
    MomcozyBabyMonitorMpegTsMuxer,
)
from tests.doubles import FakeVideoFrame, video_frame

PACKET = 188
PAT_PID = 0x0000
PMT_PID = 0x1000
VIDEO_PID = 0x0100


def packets(stream: bytes) -> list[bytes]:
    assert len(stream) % PACKET == 0
    return [stream[index : index + PACKET] for index in range(0, len(stream), PACKET)]


def pid(packet: bytes) -> int:
    return ((packet[1] & 0x1F) << 8) | packet[2]


def payload(packet: bytes) -> bytes:
    if packet[3] & 0x20:
        return packet[5 + packet[4] :]
    return packet[4:]


def elementary_stream(stream: bytes) -> bytes:
    return b"".join(
        payload(packet) for packet in packets(stream) if pid(packet) == VIDEO_PID
    )


def presentation_time(pes: bytes) -> int:
    field = pes[9:14]
    return (
        ((field[0] >> 1) & 0x07) << 30
        | field[1] << 22
        | (field[2] >> 1) << 15
        | field[3] << 7
        | field[4] >> 1
    )


def crc32_mpeg(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) if crc & 0x80000000 else crc << 1
            crc &= 0xFFFFFFFF
    return crc


def test_every_packet_is_a_transport_packet():
    muxer = MomcozyBabyMonitorMpegTsMuxer("h265")
    stream = muxer.mux(video_frame(0, keyframe=True)) + muxer.mux(video_frame(1))
    assert all(packet[0] == 0x47 for packet in packets(stream))


@pytest.mark.parametrize(("codec", "stream_type"), [("h264", 0x1B), ("h265", 0x24)])
def test_a_key_frame_is_preceded_by_the_tables_that_describe_the_stream(
    codec, stream_type
):
    muxer = MomcozyBabyMonitorMpegTsMuxer(codec)
    first = packets(muxer.mux(video_frame(0, codec=codec, keyframe=True)))
    assert [pid(packet) for packet in first[:3]] == [PAT_PID, PMT_PID, VIDEO_PID]

    for table in first[:2]:
        section = table[5 : 5 + 3 + (((table[6] & 0x0F) << 8) | table[7])]
        assert crc32_mpeg(section) == 0
    program_map = first[1][5:]
    assert program_map[12] == stream_type
    assert ((program_map[13] & 0x1F) << 8) | program_map[14] == VIDEO_PID

    later = packets(muxer.mux(video_frame(1, codec=codec)))
    assert {pid(packet) for packet in later} == {VIDEO_PID}


def test_a_frame_survives_the_packets_it_is_split_into():
    muxer = MomcozyBabyMonitorMpegTsMuxer("h265")
    for size in (1, 150, 155, 156, 157, 158, 159, 160, 340, 341, 342, 5000):
        frame = video_frame(size, keyframe=size % 2 == 0, size=size)
        pes = elementary_stream(muxer.mux(frame))
        assert pes[:4] == b"\x00\x00\x01\xe0"
        assert pes[14:] == b"\x00\x00\x00\x01\x46\x01\x50" + frame.data


def test_an_h264_frame_gets_the_delimiter_of_its_codec():
    frame = video_frame(0, codec="h264", keyframe=True)
    pes = elementary_stream(MomcozyBabyMonitorMpegTsMuxer("h264").mux(frame))
    assert pes[14:] == b"\x00\x00\x00\x01\x09\xf0" + frame.data


def test_presentation_times_follow_the_capture_times():
    muxer = MomcozyBabyMonitorMpegTsMuxer("h265")
    times = [
        presentation_time(elementary_stream(muxer.mux(video_frame(index))))
        for index in (0, 1, 25, 10)
    ]
    assert times == [90_000, 93_600, 180_000, 126_000]


def test_a_capture_time_before_the_first_one_does_not_run_the_clock_backwards():
    muxer = MomcozyBabyMonitorMpegTsMuxer("h265")
    muxer.mux(video_frame(10, keyframe=True))
    assert presentation_time(elementary_stream(muxer.mux(video_frame(5)))) == 90_000


def test_the_first_packet_of_a_frame_carries_the_clock_and_marks_key_frames():
    muxer = MomcozyBabyMonitorMpegTsMuxer("h265")
    key = packets(muxer.mux(video_frame(0, keyframe=True)))[2]
    assert key[1] & 0x40
    assert key[5] & 0x10
    assert key[5] & 0x40
    reference = int.from_bytes(key[6:12], "big") >> 15
    assert reference == 90_000 - 9_000

    other = packets(muxer.mux(video_frame(1)))[0]
    assert other[5] & 0x10
    assert not other[5] & 0x40


def test_the_continuity_counters_count_per_stream():
    muxer = MomcozyBabyMonitorMpegTsMuxer("h265")
    stream = b"".join(
        muxer.mux(video_frame(index, keyframe=True, size=3000)) for index in range(3)
    )
    for wanted in (PAT_PID, PMT_PID, VIDEO_PID):
        counters = [
            packet[3] & 0x0F for packet in packets(stream) if pid(packet) == wanted
        ]
        assert counters == [index % 16 for index in range(len(counters))]


def test_an_unknown_codec_is_refused():
    with pytest.raises(KeyError):
        MomcozyBabyMonitorMpegTsMuxer("vp9")


def test_an_empty_frame_still_yields_whole_packets():
    frame = FakeVideoFrame("h265", b"", keyframe=False, timestamp_ms=0)
    assert len(MomcozyBabyMonitorMpegTsMuxer("h265").mux(frame)) == PACKET


AUDIO_PID = 0x0101
ADTS_FRAME = b"\xff\xf1\x60\x40\x01\x7f\xfc" + b"aac-frame"


def test_a_stream_with_audio_declares_an_aac_track():
    stream = MomcozyBabyMonitorMpegTsMuxer("h265", audio=True).mux(
        video_frame(0, keyframe=True)
    )
    table = payload(packets(stream)[1])[1:]
    length = ((table[1] & 0x0F) << 8) | table[2]
    section = table[: 3 + length]
    assert crc32_mpeg(section) == 0
    entries = section[12:-4]
    assert entries[0] == 0x24
    assert ((entries[1] & 0x1F) << 8) | entries[2] == VIDEO_PID
    assert entries[5] == 0x0F, "AAC in ADTS framing"
    assert ((entries[6] & 0x1F) << 8) | entries[7] == AUDIO_PID


def test_an_audio_frame_is_carried_on_its_own_stream_at_its_capture_time():
    muxer = MomcozyBabyMonitorMpegTsMuxer("h265", audio=True)
    key = video_frame(0, keyframe=True)
    muxer.mux(key)
    stream = muxer.mux_audio(key.timestamp_ms + 1000, ADTS_FRAME)
    (packet,) = packets(stream)
    assert pid(packet) == AUDIO_PID
    assert packet[1] & 0x40, "the packet starts a PES packet"
    pes = payload(packet)
    assert pes[:4] == b"\x00\x00\x01\xc0"
    assert int.from_bytes(pes[4:6], "big") == 8 + len(ADTS_FRAME)
    assert presentation_time(pes) == 90_000 + 90_000
    assert pes[14:] == ADTS_FRAME


def test_audio_frames_keep_their_own_continuity_and_can_span_packets():
    muxer = MomcozyBabyMonitorMpegTsMuxer("h264", audio=True)
    key = video_frame(0, codec="h264", keyframe=True)
    muxer.mux(key)
    long_frame = ADTS_FRAME + bytes(400)
    stream = muxer.mux_audio(key.timestamp_ms, long_frame) + muxer.mux_audio(
        key.timestamp_ms + 64, ADTS_FRAME
    )
    audio = [packet for packet in packets(stream) if pid(packet) == AUDIO_PID]
    assert [packet[3] & 0x0F for packet in audio] == list(range(len(audio)))
    assert len(audio) == 4
    carried = b"".join(payload(packet) for packet in audio[:3])
    assert carried[14:] == long_frame


def test_audio_without_a_picture_to_go_with_is_dropped():
    muxer = MomcozyBabyMonitorMpegTsMuxer("h265", audio=True)
    assert muxer.mux_audio(1_700_000_000_000, ADTS_FRAME) == b""
    key = video_frame(1, keyframe=True)
    muxer.mux(key)
    assert muxer.mux_audio(key.timestamp_ms - 1, ADTS_FRAME) == b""
    assert muxer.mux_audio(key.timestamp_ms, ADTS_FRAME) != b""


def test_a_stream_without_audio_carries_none():
    muxer = MomcozyBabyMonitorMpegTsMuxer("h265")
    key = video_frame(0, keyframe=True)
    stream = muxer.mux(key)
    assert muxer.mux_audio(key.timestamp_ms, ADTS_FRAME) == b""
    table = payload(packets(stream)[1])[1:]
    length = ((table[1] & 0x0F) << 8) | table[2]
    assert len(table[: 3 + length][12:-4]) == 5
