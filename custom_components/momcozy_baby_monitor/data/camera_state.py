"""Typed shape of what a poll knows about one camera."""

from __future__ import annotations

from typing import TYPE_CHECKING, NotRequired, TypedDict

if TYPE_CHECKING:
    from .last_event import MomcozyBabyMonitorLastEvent


class MomcozyBabyMonitorCameraState(TypedDict):
    """What the account's device list reports about one configured camera."""

    name: str
    online: bool
    local_key: str
    firmware_version: NotRequired[str | None]
    data_points: NotRequired[dict[str, bool | int | str]]
    last_event: NotRequired[MomcozyBabyMonitorLastEvent | None]
