"""Industrial-load regression tests for the recent_blend forecast."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from src.interfaces.load_interface import LoadInterface

NOW = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)


def _interface(extra_subtract_sensors=None, **overrides):
    config = {
        "source": "homeassistant",
        "url": "http://homeassistant:8123",
        "access_token": "token",
        "load_sensor": "sensor.energy_load_power",
        "forecast_mode": "recent_blend",
        "recent_window_minutes": 5,
        "background_window_hours": 24,
        "fallback_power_w": 400000,
        "max_retries": 1,
        "retry_backoff": 0,
    }
    config.update(overrides)
    return LoadInterface(
        config, 900, "UTC", extra_subtract_sensors=extra_subtract_sensors
    )


@pytest.mark.parametrize(
    "power_w, expected_wh",
    [(100000, 25000), (400000, 100000), (700000, 175000)],
)
def test_industrial_power_is_converted_to_quarter_hour_energy(power_w, expected_wh):
    interface = _interface()
    history = [
        {
            "state": power_w,
            "last_updated": (NOW - timedelta(hours=24)).isoformat(),
        }
    ]
    with patch.object(interface, "fetch_historical_energy_data", return_value=history):
        profile = interface.get_load_profile(192, NOW)

    current_slot = NOW.hour * 4
    assert profile[current_slot] == expected_wh


def test_recent_blend_uses_one_query_and_transitions_from_five_minutes_to_24_hours():
    interface = _interface()
    history = [
        {"state": 100000, "last_updated": (NOW - timedelta(hours=24)).isoformat()},
        {"state": 700000, "last_updated": (NOW - timedelta(minutes=5)).isoformat()},
    ]
    with patch.object(
        interface, "fetch_historical_energy_data", return_value=history
    ) as fetch:
        profile = interface.get_load_profile(192, NOW)

    fetch.assert_called_once()
    metadata = interface.get_last_forecast_metadata()
    current_slot = NOW.hour * 4
    background_wh = metadata["background_average_w"] / 4

    assert metadata["short_average_w"] == 700000
    assert profile[current_slot] == 175000
    assert profile[current_slot + 4] == 175000
    assert profile[current_slot + 24] == pytest.approx(background_wh, abs=0.001)
    assert profile[current_slot + 14] == pytest.approx(
        (700000 + metadata["background_average_w"]) / 2 / 4,
        abs=0.001,
    )


def test_invalid_gap_is_not_zero_but_real_zero_load_is_preserved():
    interface = _interface()
    history = [
        {"state": 400000, "last_updated": (NOW - timedelta(hours=1)).isoformat()},
        {
            "state": "unavailable",
            "last_updated": (NOW - timedelta(minutes=5)).isoformat(),
        },
        {"state": -1, "last_updated": (NOW - timedelta(minutes=4)).isoformat()},
        {"state": 0, "last_updated": (NOW - timedelta(minutes=2)).isoformat()},
    ]
    with patch.object(interface, "fetch_historical_energy_data", return_value=history):
        profile = interface.get_load_profile(192, NOW)

    metadata = interface.get_last_forecast_metadata()
    assert metadata["short_average_w"] == 0
    assert metadata["short_valid_seconds"] == 120
    assert metadata["fallback_used"] is False
    assert profile[NOW.hour * 4] == 0


def test_missing_short_history_uses_background_mean():
    interface = _interface()
    history = [
        {"state": 400000, "last_updated": (NOW - timedelta(hours=1)).isoformat()},
        {"state": "unknown", "last_updated": (NOW - timedelta(minutes=6)).isoformat()},
    ]
    with patch.object(interface, "fetch_historical_energy_data", return_value=history):
        profile = interface.get_load_profile(192, NOW)

    metadata = interface.get_last_forecast_metadata()
    assert metadata["short_valid_seconds"] == 0
    assert metadata["short_average_w"] == 400000
    assert metadata["background_average_w"] == 400000
    assert metadata["fallback_used"] is False
    assert profile[NOW.hour * 4] == 100000


def test_recent_blend_subtracts_only_enabled_managed_load_history():
    sensors = ["sensor.pool_power"]
    interface = _interface(extra_subtract_sensors=lambda: sensors)

    def history(sensor, start, _end):
        power = 500000 if sensor == "sensor.energy_load_power" else 100000
        return [{"state": power, "last_updated": start.isoformat()}]

    with patch.object(interface, "fetch_historical_energy_data", side_effect=history) as fetch:
        assert interface.get_load_profile(192, NOW)[NOW.hour * 4] == 100000
        assert fetch.call_count == 2
        sensors.clear()
        assert interface.get_load_profile(192, NOW)[NOW.hour * 4] == 125000
        assert fetch.call_count == 3


def test_refresh_recent_blend_does_not_build_weekday_profile():
    interface = _interface()
    history = [{"state": 400000, "last_updated": (NOW - timedelta(hours=24)).isoformat()}]
    with patch.object(interface, "fetch_historical_energy_data", return_value=history), patch.object(
        interface,
        "_LoadInterface__create_load_profile_weekdays",
        side_effect=AssertionError("weekday builder must not run"),
    ):
        profile = interface.refresh_load_profile()

    assert len(profile) == 192


def test_no_valid_history_uses_visible_400_kw_fallback(caplog):
    interface = _interface()
    history = [
        {
            "state": "unavailable",
            "last_updated": (NOW - timedelta(minutes=3)).isoformat(),
        },
        {
            "state": "not-a-number",
            "last_updated": (NOW - timedelta(minutes=1)).isoformat(),
        },
    ]
    with patch.object(interface, "fetch_historical_energy_data", return_value=history):
        profile = interface.get_load_profile(192, NOW)

    metadata = interface.get_last_forecast_metadata()
    assert metadata["fallback_used"] is True
    assert metadata["fallback_power_w"] == 400000
    assert profile[NOW.hour * 4] == 100000
    assert "RECENT_BLEND FALLBACK ACTIVE" in caplog.text


def test_high_values_are_not_cut_off_in_historic_mode():
    interface = _interface(forecast_mode="historic_weekday")

    def history(_entity, start, end, _conn=None):
        return [
            {"state": 700000, "last_updated": start.isoformat()},
            {"state": 700000, "last_updated": end.isoformat()},
        ]

    with patch.object(
        interface,
        "_LoadInterface__fetch_historical_energy_data_from_homeassistant",
        side_effect=history,
    ):
        assert interface.get_load_profile_for_day(NOW, NOW + timedelta(minutes=15)) == [
            175000
        ]


def test_dst_transition_keeps_fixed_plan_length_and_finite_energy():
    interface = _interface()
    dst_now = datetime.fromisoformat("2026-10-25T02:30:00+01:00")
    history = [
        {"state": 400000, "last_updated": "2026-10-24T01:30:00+00:00"},
    ]
    with patch.object(interface, "fetch_historical_energy_data", return_value=history):
        profile = interface.get_load_profile(192, dst_now)

    assert len(profile) == 192
    assert all(value == 100000 for value in profile)
