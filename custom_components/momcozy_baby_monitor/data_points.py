"""What the camera's cloud data points mean, and how to read them."""

from __future__ import annotations

import base64
import binascii
import json
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .data import MomcozyBabyMonitorLastEvent

# The data points of a camera, by the number the cloud knows each one by.
DP_SD_STORAGE: Final = "109"
DP_SD_STATUS: Final = "110"
DP_TEMPERATURE: Final = "142"
DP_LAST_EVENT: Final = "185"

# The data points the entities read. Only these are kept from a poll: the rest
# of what a device reports includes things that are nobody's business, such as
# the key of the picture stored with its last event.
STATE_DATA_POINTS: Final[frozenset[str]] = frozenset(
    {DP_SD_STORAGE, DP_SD_STATUS, DP_TEMPERATURE}
)

# The camera reports its room temperature in tenths of a degree Celsius.
TEMPERATURE_SCALE: Final = 0.1

SD_STATUSES: Final[dict[int, str]] = {
    1: "normal",
    2: "abnormal",
    3: "insufficient_space",
    4: "formatting",
    5: "no_card",
}

# What the cloud calls the detections that leave an event behind.
EVENT_TYPES: Final[dict[str, str]] = {
    "ipc_motion": "motion",
    "ipc_bang": "sound",
    "ipc_baby_cry": "cry",
}
EVENT_TYPE_OTHER: Final = "other"

_STORAGE_FIELDS: Final = 3


def state_data_points(
    data_points: Mapping[str, object],
) -> dict[str, bool | int | str]:
    """Keep the plain values of the data points the entities read."""
    return {
        number: value
        for number, value in data_points.items()
        if number in STATE_DATA_POINTS and isinstance(value, bool | int | str)
    }


def sd_storage_kibibytes(value: object) -> tuple[int, int, int] | None:
    """
    Read the card's total, used and free space, in kibibytes.

    The camera reports them as ``total|used|free``, and as zeroes when it has
    no card, which is no reading at all.
    """
    if not isinstance(value, str):
        return None
    fields = value.split("|")
    if len(fields) != _STORAGE_FIELDS or not all(field.isdigit() for field in fields):
        return None
    total, used, free = (int(field) for field in fields)
    if total == 0:
        return None
    return total, used, free


def last_event(value: object) -> MomcozyBabyMonitorLastEvent | None:
    """
    Read what the camera last detected, and when.

    The data point is a base64 JSON message naming the detection and the
    picture stored for it, whose file name is the time it was taken. Only the
    kind and the time are kept.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        message = json.loads(base64.b64decode(value, validate=True))
    except binascii.Error, ValueError:
        return None
    if not isinstance(message, dict):
        return None
    command = message.get("cmd")
    if not isinstance(command, str):
        return None
    return {
        "type": EVENT_TYPES.get(command, EVENT_TYPE_OTHER),
        "timestamp": _event_timestamp(message.get("files")),
    }


def _event_timestamp(files: object) -> int | None:
    """Find the time in the name of the first stored file, as epoch seconds."""
    if not isinstance(files, list) or not files:
        return None
    first = files[0]
    path = first[0] if isinstance(first, list) and first else first
    if not isinstance(path, str):
        return None
    stem = path.rsplit("/", 1)[-1].split(".", 1)[0]
    return int(stem) if stem.isdigit() else None
