"""Typed shape of the last thing a camera detected."""

from __future__ import annotations

from typing import TypedDict


class MomcozyBabyMonitorLastEvent(TypedDict):
    """What a camera last detected, and when, as epoch seconds."""

    type: str
    timestamp: int | None
