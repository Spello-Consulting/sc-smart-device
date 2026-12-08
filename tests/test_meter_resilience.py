"""Resilience of RPC separate-meter status parsing (Issue 144).

The simulated fixture device short-circuits ``_get_device_status`` before the RPC
code runs, so these tests drive the real RPC separate-meter path with a mocked
``_rpc_request`` to cover both complete and (weak-signal) incomplete meter data.
"""
# ruff: noqa: SLF001  # tests intentionally exercise provider-internal helpers

from unittest.mock import MagicMock

from sc_smart_device.providers.shelly_provider import ShellyProvider


def _make_provider() -> tuple[ShellyProvider, MagicMock]:
    logger = MagicMock()
    provider = ShellyProvider(logger)
    return provider, logger


def _add_meter_device(provider: ShellyProvider, *, meters: int = 2) -> dict:
    """Register a minimal non-simulated RPC device with ``meters`` separate meters.

    Returns:
        dict: The registered device dict.
    """
    device = {
        "ID": 8,
        "Index": 0,
        "Name": "Power EM4",
        "Label": "Power EM4 (ID: 8)",
        "Simulate": False,
        "GetConfig": False,  # skip _process_device_config (avoids a network ping)
        "Protocol": "RPC",
        "MetersSeperate": True,
        "Meters": meters,
        "Outputs": 0,
        "Online": True,
        "TemperatureMonitoring": False,
    }
    provider._devices.append(device)
    for ci in range(meters):
        provider._meters.append({
            "DeviceIndex": 0,
            "ComponentIndex": ci,
            "Power": None,
            "Voltage": None,
            "Current": None,
            "PowerFactor": None,
            "Energy": None,
        })
    return device


def _em_payload() -> dict:
    return {"act_power": 120.0, "voltage": 240.0, "current": 0.5, "pf": 0.95}


def _emdata_payload() -> dict:
    return {"total_act_energy": 1234.0}


def test_complete_meter_data_parses_and_returns_true():
    """When every EM1/EM1Data call succeeds the device status parses normally."""
    provider, _ = _make_provider()
    device = _add_meter_device(provider, meters=2)

    def fake_rpc(_dev, payload):
        method = payload.get("method")
        if method == "Shelly.GetStatus":
            return True, {"sys": {"mac": "AABBCC", "uptime": 10, "restart_required": False}}
        if method == "EM1.GetStatus":
            return True, _em_payload()
        if method == "EM1Data.GetStatus":
            return True, _emdata_payload()
        return False, {}

    provider._rpc_request = fake_rpc  # type: ignore[method-assign]

    result = provider.get_device_status(8)

    assert result is True
    assert device["Online"] is True
    meters = [m for m in provider._meters if m["DeviceIndex"] == 0]
    assert all(m["Power"] == 120.0 for m in meters)
    assert all(m["Energy"] == 1234.0 for m in meters)


def test_incomplete_meter_data_treated_as_offline_not_raised():
    """Issue 144: a weak signal that drops one EM1 call must not abort the refresh.

    Previously the count mismatch raised a (non-retryable) RuntimeError that failed
    the whole refresh_status sequence. It should now be handled as a transient
    offline condition for this cycle.
    """
    provider, logger = _make_provider()
    device = _add_meter_device(provider, meters=2)

    def fake_rpc(_dev, payload):
        method = payload.get("method")
        if method == "Shelly.GetStatus":
            return True, {"sys": {"mac": "AABBCC", "uptime": 10, "restart_required": False}}
        idx = payload.get("params", {}).get("id")
        # Simulate a weak Wi-Fi blip: the second meter's EM1 call returns no data.
        if method == "EM1.GetStatus" and idx == 1:
            return False, {}
        if method == "EM1.GetStatus":
            return True, _em_payload()
        if method == "EM1Data.GetStatus":
            return True, _emdata_payload()
        return False, {}

    provider._rpc_request = fake_rpc  # type: ignore[method-assign]

    # Must not raise.
    result = provider.get_device_status(8)

    assert result is False
    assert device["Online"] is False
    warnings = [
        call.args[0]
        for call in logger.log_message.call_args_list
        if len(call.args) >= 2 and call.args[1] == "warning"
    ]
    assert any("incomplete meter data" in msg for msg in warnings)
