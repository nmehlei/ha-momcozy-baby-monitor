"""Select platform for momcozy_baby_monitor."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory

from .data_points import (
    DP_DANGER_ZONE_SENSITIVITY,
    DP_LULLABY_TRACK,
    DP_MOTION_DETECTION,
    DP_MOTION_SENSITIVITY,
    DP_NIGHT_VISION,
    DP_RECORDING_MODE,
    DP_SOUND_SENSITIVITY,
)
from .setting import MomcozyBabyMonitorSettingEntity, cameras_with

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .data import MomcozyBabyMonitorConfigEntry


@dataclass(frozen=True, kw_only=True)
class MomcozyBabyMonitorSelectDescription(SelectEntityDescription):
    """
    One setting of a camera that takes one of a few values.

    ``values`` maps what the camera calls each value to the option shown for
    it, in the order the options are offered. ``needs`` names a switch-like
    data point that has to be on for the camera to take a change: while it is
    off the select is unavailable.
    """

    data_point: str
    values: dict[str, str]
    needs: str | None = None


def _select(
    key: str, data_point: str, values: dict[str, str], needs: str | None = None
) -> MomcozyBabyMonitorSelectDescription:
    return MomcozyBabyMonitorSelectDescription(
        key=key,
        translation_key=key,
        entity_category=EntityCategory.CONFIG,
        options=list(values.values()),
        data_point=data_point,
        values=values,
        needs=needs,
    )


# The camera numbers its sensitivities from zero; the app shows them as steps
# from least to most sensitive.
_LEVELS = {str(index): f"level_{index + 1}" for index in range(5)}

SELECTS: tuple[MomcozyBabyMonitorSelectDescription, ...] = (
    # A camera with motion detection off ignores a new sensitivity, and
    # reports the lowest one from then on until detection is back on.
    _select(
        "motion_detection_sensitivity",
        DP_MOTION_SENSITIVITY,
        _LEVELS,
        needs=DP_MOTION_DETECTION,
    ),
    _select("sound_detection_sensitivity", DP_SOUND_SENSITIVITY, _LEVELS),
    _select("danger_zone_sensitivity", DP_DANGER_ZONE_SENSITIVITY, _LEVELS),
    _select("night_vision", DP_NIGHT_VISION, {"0": "auto", "1": "off", "2": "on"}),
    _select("recording_mode", DP_RECORDING_MODE, {"1": "event", "2": "continuous"}),
    _select(
        "lullaby_track",
        DP_LULLABY_TRACK,
        {str(index): f"track_{index + 1}" for index in range(8)},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 -- part of the signature Home Assistant calls
    entry: MomcozyBabyMonitorConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up a select for every multiple-choice setting each camera reports."""
    async_add_entities(
        MomcozyBabyMonitorSelect(
            coordinator=entry.runtime_data.coordinator,
            device_id=camera["device_id"],
            fallback_name=camera["name"],
            description=description,
            data_point=description.data_point,
        )
        for description in SELECTS
        for camera in cameras_with(entry, description.data_point)
    )


class MomcozyBabyMonitorSelect(MomcozyBabyMonitorSettingEntity, SelectEntity):
    """A setting of the camera that takes one of a few values."""

    entity_description: MomcozyBabyMonitorSelectDescription

    @property
    def available(self) -> bool:
        """Whether the camera would take a change to this setting right now."""
        needs = self.entity_description.needs
        if needs is not None:
            state = self.camera_state
            if not state or state.get("data_points", {}).get(needs) is not True:
                return False
        return super().available

    @property
    def current_option(self) -> str | None:
        """The option the camera is set to, if it is one that is known."""
        return self.entity_description.values.get(str(self.setting))

    async def async_select_option(self, option: str) -> None:
        """Set the camera to one of the options."""
        value = next(
            value
            for value, name in self.entity_description.values.items()
            if name == option
        )
        await self.async_change_setting(value=value)
