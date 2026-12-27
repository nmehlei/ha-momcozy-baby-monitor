from __future__ import annotations

import base64
import json

import pytest

from custom_components.momcozy_baby_monitor.data_points import (
    SETTING_DATA_POINTS,
    last_event,
    sd_storage_kibibytes,
    state_data_points,
)


def _event(message: object) -> str:
    return base64.b64encode(json.dumps(message).encode()).decode()


def test_only_the_data_points_the_entities_read_are_kept():
    kept = state_data_points(
        {"109": "1|1|0", "110": 1, "142": 215, "185": "x", "999": True, "142x": 1}
    )
    assert kept == {"109": "1|1|0", "110": 1, "142": 215}


def test_settings_are_kept_but_not_the_destructive_or_moving_ones():
    reported = {
        "104": True,
        "106": "2",
        "160": 50,
        "111": False,
        "162": False,
        "116": 3,
        "119": "0",
        "132": True,
        "174": False,
    }
    assert state_data_points(reported) == {"104": True, "106": "2", "160": 50}
    assert not SETTING_DATA_POINTS & {"111", "162", "116", "119", "132", "174"}


def test_a_value_that_is_not_plain_is_not_kept():
    assert state_data_points({"142": {"nested": 1}, "110": None}) == {}


def test_the_card_reports_total_used_and_free():
    assert sd_storage_kibibytes("1000|250|750") == (1000, 250, 750)


@pytest.mark.parametrize(
    "value", ["0|0|0", "", "1000|250", "a|b|c", "1|2|3|4", 5, None]
)
def test_a_missing_card_or_an_unreadable_value_is_no_reading(value):
    assert sd_storage_kibibytes(value) is None


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        ("ipc_motion", "motion"),
        ("ipc_bang", "sound"),
        ("ipc_baby_cry", "cry"),
        ("ipc_something_new", "other"),
    ],
)
def test_the_last_event_names_what_was_detected_and_when(command, kind):
    value = _event({"cmd": command, "files": [["/path/detect/1700000123.jpeg", "key"]]})
    assert last_event(value) == {"type": kind, "timestamp": 1_700_000_123}


@pytest.mark.parametrize(
    "files",
    [None, [], [[]], [[5]], [["/path/detect/not-a-time.jpeg", "key"]], "a-string"],
)
def test_an_event_without_a_readable_time_still_names_its_kind(files):
    assert last_event(_event({"cmd": "ipc_motion", "files": files})) == {
        "type": "motion",
        "timestamp": None,
    }


def test_a_file_listed_by_its_path_alone_is_read_too():
    value = _event({"cmd": "ipc_bang", "files": ["/path/detect/1700000123.jpeg"]})
    assert last_event(value) == {"type": "sound", "timestamp": 1_700_000_123}


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        5,
        "not base64!",
        base64.b64encode(b"not json").decode(),
        _event(["a", "list"]),
        _event({"files": []}),
        _event({"cmd": 5}),
    ],
)
def test_a_value_that_is_not_an_event_is_no_event(value):
    assert last_event(value) is None
