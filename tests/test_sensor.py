from __future__ import annotations

import copy

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.momcozy_baby_monitor.const import DOMAIN
from tests.doubles import CAMERA_STATES, DEVICE_ID

SENSORS = {
    "temperature": "sensor.feeder_temperature",
    "last_event": "sensor.feeder_last_event",
    "last_event_type": "sensor.feeder_last_event_type",
    "sd_status": "sensor.feeder_sd_card",
    "sd_free": "sensor.feeder_sd_card_free_space",
    "sd_used": "sensor.feeder_sd_card_used_space",
    "firmware_version": "sensor.feeder_firmware_version",
}


async def _refresh(hass, entry, client, states) -> None:
    client.async_camera_states.return_value = copy.deepcopy(states)
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_a_camera_gets_a_sensor_for_everything_it_reports(
    hass, setup_integration
):
    registry = er.async_get(hass)
    for key, entity_id in SENSORS.items():
        entry = registry.async_get(entity_id)
        assert entry is not None, entity_id
        assert entry.unique_id == f"{DEVICE_ID}_{key}"
    capacity = registry.async_get("sensor.feeder_sd_card_capacity")
    assert capacity is not None
    assert capacity.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_the_sensors_report_what_the_poll_returned(hass, setup_integration):
    assert hass.states.get(SENSORS["temperature"]).state == "21.5"
    assert hass.states.get(SENSORS["last_event"]).state == "2023-11-14T22:13:20+00:00"
    assert hass.states.get(SENSORS["last_event_type"]).state == "sound"
    assert hass.states.get(SENSORS["sd_status"]).state == "normal"
    # The card reports kibibytes; they are shown as gigabytes.
    assert float(hass.states.get(SENSORS["sd_free"]).state) == pytest.approx(
        1.6106, abs=1e-4
    )
    assert float(hass.states.get(SENSORS["sd_used"]).state) == pytest.approx(
        0.5369, abs=1e-4
    )
    assert hass.states.get(SENSORS["firmware_version"]).state == "1.2.3"


async def test_the_firmware_version_is_shown_on_the_device(hass, setup_integration):
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, DEVICE_ID)})
    assert device.sw_version == "1.2.3"


async def test_the_sensors_follow_the_next_poll(
    hass, setup_integration, mock_api_client, camera_states
):
    camera_states = copy.deepcopy(camera_states)
    state = camera_states[DEVICE_ID]
    state["data_points"] = {"109": "0|0|0", "110": 5, "142": 198}
    state["last_event"] = {"type": "motion", "timestamp": None}
    await _refresh(hass, setup_integration, mock_api_client, camera_states)
    assert hass.states.get(SENSORS["temperature"]).state == "19.8"
    assert hass.states.get(SENSORS["sd_status"]).state == "no_card"
    assert hass.states.get(SENSORS["sd_free"]).state == "unknown"
    assert hass.states.get(SENSORS["last_event"]).state == "unknown"
    assert hass.states.get(SENSORS["last_event_type"]).state == "motion"


async def test_values_that_make_no_sense_are_unknown(
    hass, setup_integration, mock_api_client, camera_states
):
    camera_states = copy.deepcopy(camera_states)
    state = camera_states[DEVICE_ID]
    state["data_points"] = {"109": "garbage", "110": 42, "142": "warm"}
    state["last_event"] = None
    await _refresh(hass, setup_integration, mock_api_client, camera_states)
    for key in ("temperature", "sd_status", "sd_free", "last_event", "last_event_type"):
        assert hass.states.get(SENSORS[key]).state == "unknown", key


async def test_the_sensors_go_unavailable_with_the_camera(
    hass, setup_integration, mock_api_client, camera_states
):
    camera_states = copy.deepcopy(camera_states)
    camera_states[DEVICE_ID]["online"] = False
    await _refresh(hass, setup_integration, mock_api_client, camera_states)
    assert hass.states.get(SENSORS["temperature"]).state == "unavailable"

    camera_states.clear()
    await _refresh(hass, setup_integration, mock_api_client, camera_states)
    assert hass.states.get(SENSORS["temperature"]).state == "unavailable"


class TestACameraThatReportsNothing:
    @pytest.fixture
    def camera_states(self) -> dict:
        state = copy.deepcopy(CAMERA_STATES[DEVICE_ID])
        del state["data_points"], state["last_event"], state["firmware_version"]
        return {DEVICE_ID: state}

    async def test_it_gets_no_sensors(self, hass, setup_integration):
        registry = er.async_get(hass)
        entries = er.async_entries_for_config_entry(
            registry, setup_integration.entry_id
        )
        assert not [entry for entry in entries if entry.domain == "sensor"]
