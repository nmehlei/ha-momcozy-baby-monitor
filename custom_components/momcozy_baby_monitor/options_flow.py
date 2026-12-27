"""Options flow for momcozy_baby_monitor."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.helpers import selector

from .const import (
    CONF_INCLUDE_AUDIO,
    CONF_KEEP_CONNECTED,
    CONF_MOTION_SENSITIVITY,
    CONF_WAKE_ON_SNAPSHOT,
    DEFAULT_INCLUDE_AUDIO,
    DEFAULT_KEEP_CONNECTED,
    DEFAULT_SCAN_INTERVAL_SECONDS,
    DEFAULT_WAKE_ON_SNAPSHOT,
    MIN_SCAN_INTERVAL_SECONDS,
)

if TYPE_CHECKING:
    from .data import MomcozyBabyMonitorOptionsData

DEFAULT_MOTION_SENSITIVITY = 6.0
MIN_MOTION_SENSITIVITY = 1.0
MAX_MOTION_SENSITIVITY = 60.0


class MomcozyBabyMonitorOptionsFlow(OptionsFlow):
    """Options flow for Momcozy Baby Monitor."""

    async def async_step_init(
        self,
        user_input: MomcozyBabyMonitorOptionsData | None = None,
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=dict(user_input))

        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_KEEP_CONNECTED,
                        default=options.get(
                            CONF_KEEP_CONNECTED, DEFAULT_KEEP_CONNECTED
                        ),
                    ): selector.BooleanSelector(),
                    vol.Optional(
                        CONF_WAKE_ON_SNAPSHOT,
                        default=options.get(
                            CONF_WAKE_ON_SNAPSHOT, DEFAULT_WAKE_ON_SNAPSHOT
                        ),
                    ): selector.BooleanSelector(),
                    vol.Optional(
                        CONF_INCLUDE_AUDIO,
                        default=options.get(CONF_INCLUDE_AUDIO, DEFAULT_INCLUDE_AUDIO),
                    ): selector.BooleanSelector(),
                    vol.Optional(
                        CONF_MOTION_SENSITIVITY,
                        default=options.get(
                            CONF_MOTION_SENSITIVITY, DEFAULT_MOTION_SENSITIVITY
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=MIN_MOTION_SENSITIVITY,
                            max=MAX_MOTION_SENSITIVITY,
                            step=0.5,
                            mode=selector.NumberSelectorMode.BOX,
                        ),
                    ),
                    vol.Optional(
                        CONF_SCAN_INTERVAL,
                        default=options.get(
                            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_SECONDS
                        ),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL_SECONDS,
                            step=10,
                            unit_of_measurement="s",
                            mode=selector.NumberSelectorMode.BOX,
                        ),
                    ),
                },
            ),
        )
