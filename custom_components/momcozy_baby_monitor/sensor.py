"""Sensor platform for momcozy_baby_monitor."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfInformation, UnitOfTemperature

from .data_points import (
    DP_SD_STATUS,
    DP_SD_STORAGE,
    DP_TEMPERATURE,
    EVENT_TYPE_OTHER,
    EVENT_TYPES,
    SD_STATUSES,
    TEMPERATURE_SCALE,
    sd_storage_kibibytes,
)
from .entity import MomcozyBabyMonitorEntity

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback
    from homeassistant.helpers.typing import StateType

    from .coordinator import MomcozyBabyMonitorDataUpdateCoordinator
    from .data import (
        MomcozyBabyMonitorCameraConfig,
        MomcozyBabyMonitorCameraState,
        MomcozyBabyMonitorConfigEntry,
    )

_TOTAL, _USED, _FREE = range(3)


@dataclass(frozen=True, kw_only=True)
class MomcozyBabyMonitorSensorDescription(SensorEntityDescription):
    """
    One thing the account's device list says about a camera.

    ``exists_fn`` decides whether a camera gets the sensor at all, since not
    every camera reports everything; ``value_fn`` reads its current value.
    """

    exists_fn: Callable[[MomcozyBabyMonitorCameraState], bool]
    value_fn: Callable[[MomcozyBabyMonitorCameraState], StateType | datetime]


def _data_point(state: MomcozyBabyMonitorCameraState, number: str) -> object:
    return state.get("data_points", {}).get(number)


def _has(number: str) -> Callable[[MomcozyBabyMonitorCameraState], bool]:
    return lambda state: number in state.get("data_points", {})


def _temperature(state: MomcozyBabyMonitorCameraState) -> float | None:
    value = _data_point(state, DP_TEMPERATURE)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return round(value * TEMPERATURE_SCALE, 1)


def _sd_status(state: MomcozyBabyMonitorCameraState) -> str | None:
    value = _data_point(state, DP_SD_STATUS)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return SD_STATUSES.get(value)


def _sd_storage(field: int) -> Callable[[MomcozyBabyMonitorCameraState], int | None]:
    def read(state: MomcozyBabyMonitorCameraState) -> int | None:
        storage = sd_storage_kibibytes(_data_point(state, DP_SD_STORAGE))
        return storage[field] if storage else None

    return read


def _last_event_time(state: MomcozyBabyMonitorCameraState) -> datetime | None:
    event = state.get("last_event")
    if not event or event["timestamp"] is None:
        return None
    return datetime.fromtimestamp(event["timestamp"], tz=UTC)


def _last_event_type(state: MomcozyBabyMonitorCameraState) -> str | None:
    event = state.get("last_event")
    return event["type"] if event else None


def _has_last_event(state: MomcozyBabyMonitorCameraState) -> bool:
    return state.get("last_event") is not None


SENSORS: tuple[MomcozyBabyMonitorSensorDescription, ...] = (
    MomcozyBabyMonitorSensorDescription(
        key="temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        exists_fn=_has(DP_TEMPERATURE),
        value_fn=_temperature,
    ),
    MomcozyBabyMonitorSensorDescription(
        key="last_event",
        translation_key="last_event",
        device_class=SensorDeviceClass.TIMESTAMP,
        exists_fn=_has_last_event,
        value_fn=_last_event_time,
    ),
    MomcozyBabyMonitorSensorDescription(
        key="last_event_type",
        translation_key="last_event_type",
        device_class=SensorDeviceClass.ENUM,
        options=[*EVENT_TYPES.values(), EVENT_TYPE_OTHER],
        exists_fn=_has_last_event,
        value_fn=_last_event_type,
    ),
    MomcozyBabyMonitorSensorDescription(
        key="sd_status",
        translation_key="sd_status",
        device_class=SensorDeviceClass.ENUM,
        options=list(SD_STATUSES.values()),
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=_has(DP_SD_STATUS),
        value_fn=_sd_status,
    ),
    MomcozyBabyMonitorSensorDescription(
        key="sd_free",
        translation_key="sd_free",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.KIBIBYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=_has(DP_SD_STORAGE),
        value_fn=_sd_storage(_FREE),
    ),
    MomcozyBabyMonitorSensorDescription(
        key="sd_used",
        translation_key="sd_used",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.KIBIBYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=_has(DP_SD_STORAGE),
        value_fn=_sd_storage(_USED),
    ),
    MomcozyBabyMonitorSensorDescription(
        key="sd_total",
        translation_key="sd_total",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.KIBIBYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        exists_fn=_has(DP_SD_STORAGE),
        value_fn=_sd_storage(_TOTAL),
    ),
    MomcozyBabyMonitorSensorDescription(
        key="firmware_version",
        translation_key="firmware_version",
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda state: bool(state.get("firmware_version")),
        value_fn=lambda state: state.get("firmware_version"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 -- part of the signature Home Assistant calls
    entry: MomcozyBabyMonitorConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensors each configured camera has something to report for."""
    coordinator = entry.runtime_data.coordinator
    cameras: list[MomcozyBabyMonitorCameraConfig] = list(entry.data["cameras"])
    states = coordinator.data or {}
    async_add_entities(
        MomcozyBabyMonitorSensor(
            coordinator=coordinator,
            device_id=camera["device_id"],
            fallback_name=camera["name"],
            description=description,
        )
        for camera in cameras
        if (state := states.get(camera["device_id"])) is not None
        for description in SENSORS
        if description.exists_fn(state)
    )


class MomcozyBabyMonitorSensor(MomcozyBabyMonitorEntity, SensorEntity):
    """
    Something the camera reports about itself or its room.

    The values come with the account's device list, which is polled anyway, so
    they are as fresh as the scan interval and cost no camera session.
    """

    entity_description: MomcozyBabyMonitorSensorDescription

    def __init__(
        self,
        coordinator: MomcozyBabyMonitorDataUpdateCoordinator,
        device_id: str,
        fallback_name: str,
        description: MomcozyBabyMonitorSensorDescription,
    ) -> None:
        """Bind the sensor to one camera and one thing it reports."""
        super().__init__(coordinator, device_id, fallback_name)
        self.entity_description = description

    @property
    def unique_id(self) -> str:
        """Return a unique id derived from the Tuya device id."""
        return f"{self._device_id}_{self.entity_description.key}"

    @property
    def native_value(self) -> StateType | datetime:
        """Return what the last poll reported."""
        state = self.camera_state
        return self.entity_description.value_fn(state) if state else None
