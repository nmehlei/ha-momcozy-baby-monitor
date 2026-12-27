"""Number platform for momcozy_baby_monitor."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature

from .data_points import (
    DP_BRIGHTNESS,
    DP_CONTRAST,
    DP_LULLABY_VOLUME,
    DP_SPEAKER_VOLUME,
    DP_TEMPERATURE_ALERT_MAX,
    DP_TEMPERATURE_ALERT_MIN,
    TEMPERATURE_SCALE,
)
from .setting import MomcozyBabyMonitorSettingEntity, cameras_with

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .data import MomcozyBabyMonitorConfigEntry


@dataclass(frozen=True, kw_only=True)
class MomcozyBabyMonitorNumberDescription(NumberEntityDescription):
    """
    One setting of a camera that is a number.

    The camera stores whole numbers; ``scale`` is what one of its steps is
    worth in the unit shown.
    """

    data_point: str
    scale: float = 1


def _percentage(
    key: str, data_point: str, *, minimum: int = 0
) -> MomcozyBabyMonitorNumberDescription:
    return MomcozyBabyMonitorNumberDescription(
        key=key,
        translation_key=key,
        entity_category=EntityCategory.CONFIG,
        native_unit_of_measurement=PERCENTAGE,
        native_min_value=minimum,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.SLIDER,
        data_point=data_point,
    )


def _temperature_limit(
    key: str, data_point: str
) -> MomcozyBabyMonitorNumberDescription:
    return MomcozyBabyMonitorNumberDescription(
        key=key,
        translation_key=key,
        entity_category=EntityCategory.CONFIG,
        device_class=NumberDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        native_min_value=0,
        native_max_value=60,
        native_step=0.5,
        mode=NumberMode.BOX,
        data_point=data_point,
        scale=TEMPERATURE_SCALE,
    )


NUMBERS: tuple[MomcozyBabyMonitorNumberDescription, ...] = (
    _percentage("speaker_volume", DP_SPEAKER_VOLUME, minimum=1),
    _percentage("lullaby_volume", DP_LULLABY_VOLUME),
    _percentage("brightness", DP_BRIGHTNESS),
    _percentage("contrast", DP_CONTRAST),
    _temperature_limit("temperature_alert_max", DP_TEMPERATURE_ALERT_MAX),
    _temperature_limit("temperature_alert_min", DP_TEMPERATURE_ALERT_MIN),
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 -- part of the signature Home Assistant calls
    entry: MomcozyBabyMonitorConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up a number for every numeric setting each camera reports."""
    async_add_entities(
        MomcozyBabyMonitorNumber(
            coordinator=entry.runtime_data.coordinator,
            device_id=camera["device_id"],
            fallback_name=camera["name"],
            description=description,
            data_point=description.data_point,
        )
        for description in NUMBERS
        for camera in cameras_with(entry, description.data_point)
    )


class MomcozyBabyMonitorNumber(MomcozyBabyMonitorSettingEntity, NumberEntity):
    """A setting of the camera that is a number."""

    entity_description: MomcozyBabyMonitorNumberDescription

    @property
    def native_value(self) -> float | None:
        """The setting in the unit shown, if the camera reports a number."""
        value = self.setting
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        return round(value * self.entity_description.scale, 1)

    async def async_set_native_value(self, value: float) -> None:
        """Set the camera to a value, in the whole steps it stores."""
        await self.async_change_setting(
            value=round(value / self.entity_description.scale)
        )
