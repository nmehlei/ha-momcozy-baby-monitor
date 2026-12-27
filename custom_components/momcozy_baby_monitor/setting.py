"""Base class of the entities that change a camera's settings."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from homeassistant.exceptions import HomeAssistantError

from .entity import MomcozyBabyMonitorEntity
from .exceptions import MomcozyBabyMonitorApiClientError

if TYPE_CHECKING:
    from homeassistant.helpers.entity import EntityDescription

    from .coordinator import MomcozyBabyMonitorDataUpdateCoordinator
    from .data import (
        MomcozyBabyMonitorCameraConfig,
        MomcozyBabyMonitorConfigEntry,
        MomcozyBabyMonitorPayload,
    )

# How long the camera is given to act on a change before it is read back. The
# account service reports the camera's answer within a second or two.
CONFIRM_DELAY_SECONDS = 2.5


def cameras_with(
    entry: MomcozyBabyMonitorConfigEntry, data_point: str
) -> list[MomcozyBabyMonitorCameraConfig]:
    """Return the configured cameras that report a data point."""
    states: MomcozyBabyMonitorPayload = entry.runtime_data.coordinator.data or {}
    cameras: list[MomcozyBabyMonitorCameraConfig] = list(entry.data["cameras"])
    return [
        camera
        for camera in cameras
        if (state := states.get(camera["device_id"])) is not None
        and data_point in state.get("data_points", {})
    ]


class MomcozyBabyMonitorSettingEntity(MomcozyBabyMonitorEntity):
    """
    One setting of a camera, read from the poll and changed through the cloud.

    A setting is one of the camera's data points. Changing it is a request to
    the account service, which passes it on to the camera, so it needs no
    camera session and works for an account the camera is only shared with.

    The service accepting a change does not mean the camera took it: a camera
    ignores some settings in some states, without an error. So every change is
    read back, and one the camera did not take is reported instead of shown.
    """

    def __init__(
        self,
        coordinator: MomcozyBabyMonitorDataUpdateCoordinator,
        device_id: str,
        fallback_name: str,
        description: EntityDescription,
        data_point: str,
    ) -> None:
        """Bind the entity to one data point of one camera."""
        super().__init__(coordinator, device_id, fallback_name)
        self.entity_description = description
        self._data_point = data_point

    @property
    def unique_id(self) -> str:
        """Return a unique id derived from the Tuya device id."""
        return f"{self._device_id}_{self.entity_description.key}"

    @property
    def setting(self) -> bool | int | str | None:
        """What the last poll, or the last change, says the setting is."""
        state = self.camera_state
        return state.get("data_points", {}).get(self._data_point) if state else None

    async def async_change_setting(self, *, value: bool | int | str) -> None:
        """Ask the camera to change the setting, show it, and read it back."""
        client = self.coordinator.config_entry.runtime_data.client
        try:
            await client.async_set_data_point(
                self._device_id, self._data_point, value=value
            )
        except MomcozyBabyMonitorApiClientError as exception:
            message = f"The camera's setting could not be changed: {exception}"
            raise HomeAssistantError(message) from exception
        self.coordinator.async_apply_data_point(
            self._device_id, self._data_point, value=value
        )
        await asyncio.sleep(CONFIRM_DELAY_SECONDS)
        await self.coordinator.async_refresh()
        if self.coordinator.last_update_success and self.setting != value:
            message = (
                "The camera did not take the change; it still reports "
                f"{self.setting!r} for this setting"
            )
            raise HomeAssistantError(message)
