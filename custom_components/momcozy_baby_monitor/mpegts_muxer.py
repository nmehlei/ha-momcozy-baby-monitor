"""Wraps H.264 or H.265 video, and AAC audio beside it, in MPEG-TS."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tuya_ipc_p2p_sdk import VideoFrame

_PACKET_LENGTH = 188
_HEADER_LENGTH = 4
_SYNC_BYTE = 0x47
_PAYLOAD_START = 0x40
_PAYLOAD_ONLY = 0x10
_ADAPTATION_AND_PAYLOAD = 0x30
_RANDOM_ACCESS_FLAG = 0x40
_PCR_FLAG = 0x10
_PCR_FIELD_LENGTH = 6
_PAT_PID = 0x0000
_PMT_PID = 0x1000
_VIDEO_PID = 0x0100
_AUDIO_PID = 0x0101
_PROGRAM_NUMBER = 1
_TABLE_ID_PAT = 0x00
_TABLE_ID_PMT = 0x02
_VIDEO_STREAM_ID = 0xE0
_AUDIO_STREAM_ID = 0xC0
_AUDIO_STREAM_TYPE = 0x0F
_PES_TIMESTAMP_HEADER = b"\x80\x80\x05"
_CLOCK_HZ = 90_000
_TIMESTAMP_MASK = (1 << 33) - 1

# The stream's clock starts ahead of zero so the program clock reference, which
# runs a little behind the presentation times, never has to be negative.
_START_TICKS = _CLOCK_HZ
_PCR_LEAD_TICKS = _CLOCK_HZ // 10

_STREAM_TYPES = {"h264": 0x1B, "h265": 0x24}
_ACCESS_UNIT_DELIMITERS = {
    "h264": b"\x00\x00\x00\x01\x09\xf0",
    "h265": b"\x00\x00\x00\x01\x46\x01\x50",
}


def _crc32_mpeg(data: bytes) -> int:
    """Return the CRC-32/MPEG-2 a program table ends with."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) if crc & 0x80000000 else crc << 1
            crc &= 0xFFFFFFFF
    return crc


def _section(table_id: int, body: bytes) -> bytes:
    """Build one program-specific-information section around its body."""
    length = 5 + len(body) + 4
    section = (
        bytes([table_id, 0xB0 | (length >> 8), length & 0xFF])
        + _PROGRAM_NUMBER.to_bytes(2, "big")
        + b"\xc1\x00\x00"
        + body
    )
    return section + _crc32_mpeg(section).to_bytes(4, "big")


def _timestamp(marker: int, ticks: int) -> bytes:
    """Encode a 33-bit presentation time the way a PES header carries it."""
    return bytes(
        [
            (marker << 4) | (((ticks >> 30) & 0x07) << 1) | 1,
            (ticks >> 22) & 0xFF,
            (((ticks >> 15) & 0x7F) << 1) | 1,
            (ticks >> 7) & 0xFF,
            ((ticks & 0x7F) << 1) | 1,
        ]
    )


class MomcozyBabyMonitorMpegTsMuxer:
    """
    Packs video frames into a single-program MPEG-TS stream.

    The camera already produces H.264 or H.265, which is what every consumer
    of the loopback stream wants, so the frames only need a container. Doing
    that here rather than in an ffmpeg process keeps the capture times the
    camera stamped on the frames — a raw elementary stream on a pipe has none,
    and a demuxer then has to invent them from an assumed frame rate — and
    costs nothing to run.

    The tables are repeated ahead of every key frame, so a consumer can start
    reading at any of them.

    A stream built with ``audio`` also declares an AAC track, whose ADTS
    frames are placed on the same clock as the video by the capture times they
    are given with.
    """

    def __init__(self, codec: str, *, audio: bool = False) -> None:
        """Describe the stream by its video codec and whether it carries audio."""
        self._stream_type = _STREAM_TYPES[codec]
        self._delimiter = _ACCESS_UNIT_DELIMITERS[codec]
        self._audio = audio
        self._counters: dict[int, int] = {}
        self._first_timestamp_ms: int | None = None

    def mux(self, frame: VideoFrame) -> bytes:
        """Return the transport packets that carry one frame."""
        if self._first_timestamp_ms is None:
            self._first_timestamp_ms = frame.timestamp_ms
        elapsed_ms = max(0, frame.timestamp_ms - self._first_timestamp_ms)
        ticks = (_START_TICKS + elapsed_ms * _CLOCK_HZ // 1000) & _TIMESTAMP_MASK
        packets = bytearray()
        if frame.keyframe:
            packets += self._tables()
        pes = (
            b"\x00\x00\x01"
            + bytes([_VIDEO_STREAM_ID])
            + b"\x00\x00"
            + _PES_TIMESTAMP_HEADER
            + _timestamp(0x2, ticks)
            + self._delimiter
            + frame.data
        )
        packets += self._packetize(pes, ticks, frame.keyframe)
        return bytes(packets)

    def mux_audio(self, timestamp_ms: int, frame: bytes) -> bytes:
        """
        Return the transport packets that carry one ADTS frame of AAC.

        Audio from before the first video frame has no picture to go with and
        no place on a clock that starts there, so it is dropped.
        """
        first = self._first_timestamp_ms
        if not self._audio or first is None or timestamp_ms < first:
            return b""
        elapsed_ms = timestamp_ms - first
        ticks = (_START_TICKS + elapsed_ms * _CLOCK_HZ // 1000) & _TIMESTAMP_MASK
        body = _PES_TIMESTAMP_HEADER + _timestamp(0x2, ticks) + frame
        pes = (
            b"\x00\x00\x01"
            + bytes([_AUDIO_STREAM_ID])
            + len(body).to_bytes(2, "big")
            + body
        )
        return self._packetize(pes, None, keyframe=False, pid=_AUDIO_PID)

    def _tables(self) -> bytes:
        """Build the program association and program map tables."""
        pat = _section(
            _TABLE_ID_PAT,
            _PROGRAM_NUMBER.to_bytes(2, "big") + (0xE000 | _PMT_PID).to_bytes(2, "big"),
        )
        pmt = _section(
            _TABLE_ID_PMT,
            (0xE000 | _VIDEO_PID).to_bytes(2, "big")
            + b"\xf0\x00"
            + bytes([self._stream_type])
            + (0xE000 | _VIDEO_PID).to_bytes(2, "big")
            + b"\xf0\x00"
            + (
                bytes([_AUDIO_STREAM_TYPE])
                + (0xE000 | _AUDIO_PID).to_bytes(2, "big")
                + b"\xf0\x00"
                if self._audio
                else b""
            ),
        )
        return self._table_packet(_PAT_PID, pat) + self._table_packet(_PMT_PID, pmt)

    def _table_packet(self, pid: int, section: bytes) -> bytes:
        """Wrap one table section in a transport packet."""
        payload = b"\x00" + section
        header = self._header(pid, _PAYLOAD_START, _PAYLOAD_ONLY)
        return header + payload.ljust(_PACKET_LENGTH - _HEADER_LENGTH, b"\xff")

    def _header(self, pid: int, start: int, control: int) -> bytes:
        """Build a transport packet header and advance the continuity counter."""
        counter = self._counters.get(pid, 0)
        self._counters[pid] = (counter + 1) & 0x0F
        return bytes([_SYNC_BYTE, start | (pid >> 8), pid & 0xFF, control | counter])

    def _packetize(
        self,
        pes: bytes,
        ticks: int | None,
        keyframe: bool,  # noqa: FBT001
        pid: int = _VIDEO_PID,
    ) -> bytes:
        """
        Split one PES packet into transport packets.

        The first packet of a video frame carries the program clock, which is
        why video is given its time here and audio is not.
        """
        packets = bytearray()
        adaptation: bytes | None = None
        if ticks is not None:
            reference = (ticks - _PCR_LEAD_TICKS) & _TIMESTAMP_MASK
            adaptation = bytes(
                [_PCR_FLAG | (_RANDOM_ACCESS_FLAG if keyframe else 0)]
            ) + ((reference << 15) | 0x7E00).to_bytes(_PCR_FIELD_LENGTH, "big")
        cursor = 0
        start = _PAYLOAD_START
        while cursor < len(pes):
            room = _PACKET_LENGTH - _HEADER_LENGTH
            if adaptation is not None:
                room -= 1 + len(adaptation)
            chunk = pes[cursor : cursor + room]
            cursor += len(chunk)
            adaptation = _stuffed(adaptation, room - len(chunk))
            if adaptation is None:
                packets += self._header(pid, start, _PAYLOAD_ONLY)
            else:
                packets += self._header(pid, start, _ADAPTATION_AND_PAYLOAD)
                packets += bytes([len(adaptation)]) + adaptation
            packets += chunk
            adaptation = None
            start = 0
        return bytes(packets)


def _stuffed(adaptation: bytes | None, missing: int) -> bytes | None:
    """
    Grow an adaptation field by the bytes a short payload leaves unused.

    A packet without one gains it: its length byte fills the first missing
    byte, a flags byte the second, and stuffing the rest.
    """
    if not missing:
        return adaptation
    if adaptation is not None:
        return adaptation + b"\xff" * missing
    if missing == 1:
        return b""
    return b"\x00" + b"\xff" * (missing - 2)
