"""Firmware-status parsing tests for the Shelly provider.

These cover the static helpers that translate raw Shelly API replies into the
normalized ``Firmware`` / ``FirmwareID`` / ``UpdateAvailable`` /
``AvailableFirmware`` fields on a device dict, for both the Gen2+ RPC and the
Gen1 REST protocols.
"""
# ruff: noqa: SLF001  # tests intentionally exercise provider-internal helpers

from sc_smart_device.providers import ShellyProvider


def _blank_device() -> dict:
    """Return a device dict with the firmware fields at their defaults."""
    return {
        "Firmware": None,
        "FirmwareID": None,
        "UpdateAvailable": False,
        "AvailableFirmware": None,
    }


# ── RPC (Gen2+) — Shelly.GetStatus sys.available_updates ──────────────────────


def test_rpc_update_available():
    """A stable update in sys.available_updates sets the available version."""
    device = _blank_device()
    result_data = {"sys": {"available_updates": {"stable": {"version": "1.5.0"}}}}
    ShellyProvider._apply_rpc_firmware_updates(device, result_data)
    assert device["UpdateAvailable"] is True
    assert device["AvailableFirmware"] == "1.5.0"


def test_rpc_no_update():
    """An empty available_updates means the device is up to date."""
    device = _blank_device()
    result_data = {"sys": {"available_updates": {}}}
    ShellyProvider._apply_rpc_firmware_updates(device, result_data)
    assert device["UpdateAvailable"] is False
    assert device["AvailableFirmware"] is None


def test_rpc_missing_sys():
    """A reply with no sys block leaves the device marked up to date."""
    device = _blank_device()
    ShellyProvider._apply_rpc_firmware_updates(device, {})
    assert device["UpdateAvailable"] is False
    assert device["AvailableFirmware"] is None


def test_rpc_beta_only_is_not_a_stable_update():
    """A beta-only update does not count as an available stable update."""
    device = _blank_device()
    result_data = {"sys": {"available_updates": {"beta": {"version": "1.6.0-beta1"}}}}
    ShellyProvider._apply_rpc_firmware_updates(device, result_data)
    assert device["UpdateAvailable"] is False
    assert device["AvailableFirmware"] is None


# ── REST (Gen1) — /status update block ────────────────────────────────────────


def test_rest_update_available():
    """has_update True records the running and the available versions."""
    device = _blank_device()
    result_data = {
        "update": {
            "has_update": True,
            "old_version": "20230913-111730/v1.14.0-gcb84623",
            "new_version": "20231219-134356/v1.14.1-gde23fa8",
        }
    }
    ShellyProvider._apply_rest_firmware_updates(device, result_data)
    assert device["Firmware"] == "20230913-111730/v1.14.0-gcb84623"
    assert device["UpdateAvailable"] is True
    assert device["AvailableFirmware"] == "20231219-134356/v1.14.1-gde23fa8"


def test_rest_no_update():
    """has_update False records the running version and no available version."""
    device = _blank_device()
    result_data = {
        "update": {
            "has_update": False,
            "old_version": "20230913-111730/v1.14.0-gcb84623",
            "new_version": "20230913-111730/v1.14.0-gcb84623",
        }
    }
    ShellyProvider._apply_rest_firmware_updates(device, result_data)
    assert device["Firmware"] == "20230913-111730/v1.14.0-gcb84623"
    assert device["UpdateAvailable"] is False
    assert device["AvailableFirmware"] is None


def test_rest_missing_update_block():
    """A reply with no update block leaves the firmware fields unset."""
    device = _blank_device()
    ShellyProvider._apply_rest_firmware_updates(device, {})
    assert device["Firmware"] is None
    assert device["UpdateAvailable"] is False
    assert device["AvailableFirmware"] is None
