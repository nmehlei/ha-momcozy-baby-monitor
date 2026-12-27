from __future__ import annotations

import copy
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.momcozy_baby_monitor.exceptions import (
    MomcozyBabyMonitorApiClientCommunicationError,
)
from custom_components.momcozy_baby_monitor.number import NUMBERS
from custom_components.momcozy_baby_monitor.select import SELECTS
from custom_components.momcozy_baby_monitor.switch import SWITCHES
from tests.doubles import CAMERA_STATES, DEVICE_ID

WATERMARK = "switch.feeder_time_watermark"
LULLABY = "switch.feeder_lullaby"
SENSITIVITY = "select.feeder_motion_detection_sensitivity"
NIGHT_VISION = "select.feeder_night_vision"
VOLUME = "number.feeder_speaker_volume"
ALERT_MAX = "number.feeder_temperature_alert_upper_limit"


@pytest.fixture(autouse=True)
def no_confirm_delay(monkeypatch) -> None:
    monkeypatch.setattr(
        "custom_components.momcozy_baby_monitor.setting.CONFIRM_DELAY_SECONDS", 0
    )


@pytest.fixture
def set_data_point(mock_api_client) -> AsyncMock:
    """A camera that takes every change: the next poll reports it."""

    async def take(device_id: str, number: str, *, value: bool | int | str) -> None:
        states = copy.deepcopy(mock_api_client.async_camera_states.return_value)
        states[device_id]["data_points"][number] = value
        mock_api_client.async_camera_states.return_value = states

    mock_api_client.async_set_data_point = AsyncMock(side_effect=take)
    return mock_api_client.async_set_data_point


async def _call(hass, domain: str, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(
        domain, service, {"entity_id": entity_id, **data}, blocking=True
    )
    await hass.async_block_till_done()


async def test_a_camera_gets_an_entity_for_every_setting_it_reports(
    hass, setup_integration
):
    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, setup_integration.entry_id)
    for domain, descriptions in (
        ("switch", SWITCHES),
        ("select", SELECTS),
        ("number", NUMBERS),
    ):
        unique_ids = {entry.unique_id for entry in entries if entry.domain == domain}
        assert unique_ids == {
            f"{DEVICE_ID}_{description.key}" for description in descriptions
        }
    assert all(
        entry.entity_category == "config"
        for entry in entries
        if entry.domain in {"switch", "select", "number"}
    )


async def test_nothing_can_format_the_card_restart_or_move_the_camera():
    offered = {
        description.data_point for description in (*SWITCHES, *SELECTS, *NUMBERS)
    }
    assert not offered & {"111", "162", "116", "119", "132", "174", "175", "176"}
    assert not offered & {"177", "178", "179"}


async def test_the_settings_show_what_the_poll_reported(hass, setup_integration):
    assert hass.states.get(WATERMARK).state == "on"
    assert hass.states.get("switch.feeder_privacy_mode").state == "off"
    assert hass.states.get(LULLABY).state == "off"
    assert hass.states.get(SENSITIVITY).state == "level_2"
    assert hass.states.get(NIGHT_VISION).state == "auto"
    assert hass.states.get("select.feeder_recording_mode").state == "continuous"
    assert hass.states.get("select.feeder_lullaby_track").state == "track_4"
    assert float(hass.states.get(VOLUME).state) == 50
    assert float(hass.states.get(ALERT_MAX).state) == 30.0
    assert (
        float(hass.states.get("number.feeder_temperature_alert_lower_limit").state)
        == 18.0
    )


async def test_a_switch_changes_its_data_point_and_shows_it_at_once(
    hass, setup_integration, set_data_point
):
    await _call(hass, "switch", "turn_off", WATERMARK)
    set_data_point.assert_awaited_once_with(DEVICE_ID, "104", value=False)
    assert hass.states.get(WATERMARK).state == "off"

    await _call(hass, "switch", "turn_on", WATERMARK)
    set_data_point.assert_awaited_with(DEVICE_ID, "104", value=True)
    assert hass.states.get(WATERMARK).state == "on"


async def test_a_switch_over_an_enumeration_writes_its_values(
    hass, setup_integration, set_data_point
):
    await _call(hass, "switch", "turn_on", LULLABY)
    set_data_point.assert_awaited_once_with(DEVICE_ID, "233", value="1")
    assert hass.states.get(LULLABY).state == "on"
    await _call(hass, "switch", "turn_off", LULLABY)
    set_data_point.assert_awaited_with(DEVICE_ID, "233", value="0")


async def test_a_select_writes_the_value_the_camera_knows_the_option_by(
    hass, setup_integration, set_data_point
):
    await _call(hass, "select", "select_option", SENSITIVITY, option="level_4")
    set_data_point.assert_awaited_once_with(DEVICE_ID, "106", value="3")
    assert hass.states.get(SENSITIVITY).state == "level_4"

    await _call(hass, "select", "select_option", NIGHT_VISION, option="on")
    set_data_point.assert_awaited_with(DEVICE_ID, "108", value="2")


async def test_a_number_writes_the_whole_steps_the_camera_stores(
    hass, setup_integration, set_data_point
):
    await _call(hass, "number", "set_value", VOLUME, value=35)
    set_data_point.assert_awaited_once_with(DEVICE_ID, "160", value=35)
    assert float(hass.states.get(VOLUME).state) == 35

    await _call(hass, "number", "set_value", ALERT_MAX, value=27.5)
    set_data_point.assert_awaited_with(DEVICE_ID, "240", value=275)
    assert float(hass.states.get(ALERT_MAX).state) == 27.5


async def test_a_change_the_cloud_refuses_is_reported_and_not_shown(
    hass, setup_integration, set_data_point
):
    set_data_point.side_effect = MomcozyBabyMonitorApiClientCommunicationError("no")
    with pytest.raises(HomeAssistantError, match="could not be changed"):
        await _call(hass, "switch", "turn_off", WATERMARK)
    assert hass.states.get(WATERMARK).state == "on"


async def test_a_change_the_camera_ignores_is_reported_and_not_kept(
    hass, setup_integration, mock_api_client
):
    # The cloud accepts the change, and the camera goes on reporting the old value.
    mock_api_client.async_set_data_point = AsyncMock(return_value=None)
    with pytest.raises(HomeAssistantError, match="did not take the change"):
        await _call(hass, "switch", "turn_off", WATERMARK)
    assert hass.states.get(WATERMARK).state == "on"


async def test_a_change_is_kept_when_it_cannot_be_read_back(
    hass, setup_integration, mock_api_client
):
    mock_api_client.async_set_data_point = AsyncMock(return_value=None)
    mock_api_client.async_camera_states.side_effect = (
        MomcozyBabyMonitorApiClientCommunicationError("no")
    )
    await _call(hass, "switch", "turn_off", WATERMARK)
    mock_api_client.async_set_data_point.assert_awaited_once()


async def test_the_motion_sensitivity_needs_motion_detection_on(
    hass, setup_integration, mock_api_client
):
    assert hass.states.get(SENSITIVITY).state != "unavailable"
    states = copy.deepcopy(CAMERA_STATES)
    states[DEVICE_ID]["data_points"]["134"] = False
    mock_api_client.async_camera_states.return_value = states
    await setup_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(SENSITIVITY).state == "unavailable"


async def test_values_the_integration_does_not_know_are_unknown(
    hass, setup_integration, mock_api_client
):
    states = copy.deepcopy(CAMERA_STATES)
    states[DEVICE_ID]["data_points"].update(
        {"104": "maybe", "106": "9", "160": "loud", "233": "7"}
    )
    mock_api_client.async_camera_states.return_value = states
    await setup_integration.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    for entity_id in (WATERMARK, SENSITIVITY, VOLUME, LULLABY):
        assert hass.states.get(entity_id).state == "unknown", entity_id


async def test_a_change_before_any_poll_is_only_sent(hass, setup_integration):
    coordinator = setup_integration.runtime_data.coordinator
    coordinator.async_apply_data_point("not-a-camera", "104", value=False)
    coordinator.data = None
    coordinator.async_apply_data_point(DEVICE_ID, "104", value=False)
    assert coordinator.data is None


class TestACameraThatReportsFewerSettings:
    @pytest.fixture
    def camera_states(self) -> dict:
        states = copy.deepcopy(CAMERA_STATES)
        del states[DEVICE_ID]["data_points"]["101"]
        return states

    @pytest.mark.usefixtures("setup_integration")
    async def test_it_gets_no_entity_for_what_it_does_not_report(self, hass):
        assert hass.states.get("switch.feeder_status_indicator") is None
        assert hass.states.get(WATERMARK) is not None
