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
DP_STATUS_INDICATOR: Final = "101"
DP_FLIP: Final = "103"
DP_TIME_WATERMARK: Final = "104"
DP_PRIVACY_MODE: Final = "105"
DP_MOTION_SENSITIVITY: Final = "106"
DP_NIGHT_VISION: Final = "108"
DP_SD_STORAGE: Final = "109"
DP_SD_STATUS: Final = "110"
DP_MOTION_DETECTION: Final = "134"
DP_SOUND_DETECTION: Final = "139"
DP_SOUND_SENSITIVITY: Final = "140"
DP_TEMPERATURE: Final = "142"
DP_SD_RECORDING: Final = "150"
DP_RECORDING_MODE: Final = "151"
DP_SPEAKER_VOLUME: Final = "160"
DP_CRY_DETECTION: Final = "167"
DP_MOTION_AREA: Final = "168"
DP_LAST_EVENT: Final = "185"
DP_CONTRAST: Final = "192"
DP_BRIGHTNESS: Final = "193"
DP_RECORD_WITHOUT_AUDIO: Final = "197"
DP_LULLABY_PLAYING: Final = "233"
DP_LULLABY_TRACK: Final = "234"
DP_LULLABY_VOLUME: Final = "235"
DP_TEMPERATURE_ALERT: Final = "236"
DP_TEMPERATURE_ALERT_MAX: Final = "240"
DP_TEMPERATURE_ALERT_MIN: Final = "241"
DP_DANGER_ZONE: Final = "247"
DP_DANGER_ZONE_SENSITIVITY: Final = "248"

# The settings an account can change, the one a camera is shared with
# included. Deliberately not among them: formatting the card and restarting
# the camera, which are too easy to trigger by accident from a dashboard, and
# everything that moves the camera, which a shared account is not offered.
SETTING_DATA_POINTS: Final[frozenset[str]] = frozenset(
    {
        DP_STATUS_INDICATOR,
        DP_FLIP,
        DP_TIME_WATERMARK,
        DP_PRIVACY_MODE,
        DP_MOTION_SENSITIVITY,
        DP_NIGHT_VISION,
        DP_MOTION_DETECTION,
        DP_SOUND_DETECTION,
        DP_SOUND_SENSITIVITY,
        DP_SD_RECORDING,
        DP_RECORDING_MODE,
        DP_SPEAKER_VOLUME,
        DP_CRY_DETECTION,
        DP_MOTION_AREA,
        DP_CONTRAST,
        DP_BRIGHTNESS,
        DP_RECORD_WITHOUT_AUDIO,
        DP_LULLABY_PLAYING,
        DP_LULLABY_TRACK,
        DP_LULLABY_VOLUME,
        DP_TEMPERATURE_ALERT,
        DP_TEMPERATURE_ALERT_MAX,
        DP_TEMPERATURE_ALERT_MIN,
        DP_DANGER_ZONE,
        DP_DANGER_ZONE_SENSITIVITY,
    }
)

# The data points the entities read. Only these are kept from a poll: the rest
# of what a device reports includes things that are nobody's business, such as
# the key of the picture stored with its last event.
STATE_DATA_POINTS: Final[frozenset[str]] = SETTING_DATA_POINTS | {
    DP_SD_STORAGE,
    DP_SD_STATUS,
    DP_TEMPERATURE,
}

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
