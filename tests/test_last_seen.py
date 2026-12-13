"""LastSeen device attribute tests (Issue 14).

``LastSeen`` records the local datetime of the last successful status retrieval
from a device. It must be set on success, left unchanged when a status request
fails, and exposed through ``SmartDeviceView.get_device_last_seen()``.
"""
# ruff: noqa: SLF001  # tests intentionally exercise provider-internal helpers

import datetime as dt
from unittest.mock import MagicMock

import pytest
from sc_fixtures import DEVICE_ID, TASMOTA_DEVICE_ID, smart_device
from sc_foundation import DateHelper

from sc_smart_device.providers.shelly_provider import ShellyProvider
from sc_smart_device.providers.tasmota_provider import TasmotaProvider

_EARLIER = dt.datetime(2020, 1, 1, 12, 0, tzinfo=dt.UTC)


def _add_shelly_device(provider: ShellyProvider) -> dict:
    """Register a minimal non-simulated RPC Shelly device with no components.

    Returns:
        dict: The registered device dict.
    """
    device = {
        "ID": 7,
        "Index": 0,
        "Name": "Shelly Test",
        "Label": "Shelly Test (ID: 7)",
        "Simulate": False,
        "GetConfig": False,  # skip _process_device_config (avoids a network ping)
        "Protocol": "RPC",
        "MetersSeperate": False,
        "Meters": 0,
        "Outputs": 0,
        "Online": True,
        "LastSeen": _EARLIER,
        "TemperatureMonitoring": False,
    }
    provider._devices.append(device)
    return device


def _add_tasmota_device(provider: TasmotaProvider) -> dict:
    """Register a minimal non-simulated Tasmota device with no components.

    Returns:
        dict: The registered device dict.
    """
    device = {
        "ID": 9,
        "Index": 0,
        "Name": "Tasmota Test",
        "Label": "Tasmota Test (ID: 9)",
        "Simulate": False,
        "Hostname": "tasmota.test",
        "Outputs": 0,
        "Meters": 0,
        "Online": True,
        "LastSeen": _EARLIER,
    }
    provider._devices.append(device)
    return device


def _assert_recent_local(value: object, before: dt.datetime) -> None:
    """Assert ``value`` is a timezone-aware datetime taken at or after ``before``."""
    assert isinstance(value, dt.datetime)
    assert value.tzinfo is not None, "LastSeen should be timezone-aware (local time)"
    assert before <= value <= DateHelper.now()


# ── Shelly ───────────────────────────────────────────────────────────────────


def test_shelly_success_sets_last_seen():
    """A successful Shelly status retrieval stamps LastSeen with the local time."""
    provider = ShellyProvider(MagicMock())
    device = _add_shelly_device(provider)
    provider._rpc_request = MagicMock(  # type: ignore[method-assign]
        return_value=(True, {"sys": {"mac": "AABBCC", "uptime": 10}}),
    )

    before = DateHelper.now()
    assert provider.get_device_status(7) is True
    _assert_recent_local(device["LastSeen"], before)


def test_shelly_failure_keeps_last_seen():
    """A failed Shelly status request leaves LastSeen at its previous value."""
    provider = ShellyProvider(MagicMock())
    device = _add_shelly_device(provider)
    provider._rpc_request = MagicMock(return_value=(False, {}))  # type: ignore[method-assign]

    assert provider.get_device_status(7) is False
    assert device["LastSeen"] == _EARLIER


# ── Tasmota ──────────────────────────────────────────────────────────────────


def test_tasmota_success_sets_last_seen():
    """A successful Tasmota status retrieval stamps LastSeen with the local time."""
    provider = TasmotaProvider(MagicMock())
    device = _add_tasmota_device(provider)
    provider._http_request = MagicMock(  # type: ignore[method-assign]
        return_value=(True, {"StatusNET": {"Mac": "AABBCC"}}),
    )

    before = DateHelper.now()
    assert provider.get_device_status(9) is True
    _assert_recent_local(device["LastSeen"], before)


def test_tasmota_failure_keeps_last_seen():
    """A failed Tasmota status request leaves LastSeen at its previous value."""
    provider = TasmotaProvider(MagicMock())
    device = _add_tasmota_device(provider)
    provider._http_request = MagicMock(return_value=(False, {}))  # type: ignore[method-assign]

    assert provider.get_device_status(9) is False
    assert device["LastSeen"] == _EARLIER


# ── Simulated devices and the view ───────────────────────────────────────────


@pytest.mark.parametrize("device_id", [DEVICE_ID, TASMOTA_DEVICE_ID])
def test_simulated_device_last_seen_in_view(device_id: int):
    """Simulated devices are stamped on refresh and the view exposes LastSeen."""
    before = DateHelper.now()
    assert smart_device.get_device_status(device_id) is True

    device = smart_device.get_device(device_id)
    _assert_recent_local(device["LastSeen"], before)

    view = smart_device.get_view()
    assert view.get_device_last_seen(device_id) == device["LastSeen"]
    assert view.get_device_value(device_id, "LastSeen") == device["LastSeen"]


def test_view_last_seen_invalid_device():
    """get_device_last_seen() rejects an unknown device ID."""
    view = smart_device.get_view()
    with pytest.raises(IndexError):
        view.get_device_last_seen(9999)
