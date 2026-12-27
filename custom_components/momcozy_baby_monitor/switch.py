"""Switch platform for momcozy_baby_monitor."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory

from .data_points import (
    DP_CRY_DETECTION,
    DP_DANGER_ZONE,
    DP_FLIP,
    DP_LULLABY_PLAYING,
    DP_MOTION_AREA,
    DP_MOTION_DETECTION,
    DP_PRIVACY_MODE,
    DP_RECORD_WITHOUT_AUDIO,
    DP_SD_RECORDING,
    DP_SOUND_DETECTION,
    DP_STATUS_INDICATOR,
    DP_TEMPERATURE_ALERT,
    DP_TIME_WATERMARK,
)
from .setting import MomcozyBabyMonitorSettingEntity, cameras_with

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .data import MomcozyBabyMonitorConfigEntry


@dataclass(frozen=True, kw_only=True)
class MomcozyBabyMonitorSwitchDescription(SwitchEntityDescription):
    """
    One setting of a camera that is either on or off.

    Most are booleans. A few are a two-value enumeration instead, whose values
    are then given as ``on_value`` and ``off_value``.
    """

    data_point: str
    on_value: bool | str = True
    off_value: bool | str = False


def _switch(
    key: str,
    data_point: str,
    *,
    on_value: bool | str = True,
    off_value: bool | str = False,
) -> MomcozyBabyMonitorSwitchDescription:
    return MomcozyBabyMonitorSwitchDescription(
        key=key,
        translation_key=key,
        entity_category=EntityCategory.CONFIG,
        data_point=data_point,
        on_value=on_value,
        off_value=off_value,
    )


SWITCHES: tuple[MomcozyBabyMonitorSwitchDescription, ...] = (
    _switch("motion_detection", DP_MOTION_DETECTION),
    _switch("sound_detection", DP_SOUND_DETECTION),
    _switch("cry_detection", DP_CRY_DETECTION),
    _switch("danger_zone", DP_DANGER_ZONE),
    _switch("motion_area", DP_MOTION_AREA),
    _switch("temperature_alert", DP_TEMPERATURE_ALERT),
    _switch("privacy_mode", DP_PRIVACY_MODE),
    _switch("status_indicator", DP_STATUS_INDICATOR),
    _switch("flip", DP_FLIP),
    _switch("time_watermark", DP_TIME_WATERMARK),
    _switch("sd_recording", DP_SD_RECORDING),
    _switch("record_without_audio", DP_RECORD_WITHOUT_AUDIO),
    _switch("lullaby", DP_LULLABY_PLAYING, on_value="1", off_value="0"),
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 -- part of the signature Home Assistant calls
    entry: MomcozyBabyMonitorConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up a switch for every on/off setting each camera reports."""
    async_add_entities(
        MomcozyBabyMonitorSwitch(
            coordinator=entry.runtime_data.coordinator,
            device_id=camera["device_id"],
            fallback_name=camera["name"],
            description=description,
            data_point=description.data_point,
        )
        for description in SWITCHES
        for camera in cameras_with(entry, description.data_point)
    )


class MomcozyBabyMonitorSwitch(MomcozyBabyMonitorSettingEntity, SwitchEntity):
    """A setting of the camera that is either on or off."""

    entity_description: MomcozyBabyMonitorSwitchDescription

    @property
    def is_on(self) -> bool | None:
        """Whether the setting is on, if the camera reports it either way."""
        value = self.setting
        if value == self.entity_description.on_value:
            return True
        if value == self.entity_description.off_value:
            return False
        return None

    async def async_turn_on(self, **_kwargs: object) -> None:
        """Turn the setting on."""
        await self.async_change_setting(value=self.entity_description.on_value)

    async def async_turn_off(self, **_kwargs: object) -> None:
        """Turn the setting off."""
        await self.async_change_setting(value=self.entity_description.off_value)
