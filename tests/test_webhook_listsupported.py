"""Tests for supported-webhook enumeration robustness (issue #8).

A Shelly firmware upgrade on Gen3 energy meters (e.g. ``ShellyEMG3``) made
``Webhook.ListSupported`` responses exceed the device's 2000-byte RPC limit,
so the device replies ``-113 "Response bigger than 2000!!"``. Previously
``_set_supported_webhooks()`` re-raised that as fatal, crashing the host app
even when webhooks were disabled. These tests cover the three fixes:

* ``initialize_settings`` only touches webhook methods when webhooks are enabled;
* ``Webhook.ListSupported`` is skipped for meter-only devices;
* any ``Webhook.ListSupported`` failure (``-113`` or otherwise) is logged and
  non-fatal, and the loop continues to the next device.
"""
# ruff: noqa: SLF001  (these tests deliberately exercise provider internals)

import threading

import pytest
from sc_fixtures import logger

from sc_smart_device.providers.shelly_provider import (
    RPC_RESPONSE_TOO_LARGE_CODE,
    ShellyProvider,
)


def _device(index: int, name: str, *, online: bool = True) -> dict:
    """Build a minimal online RPC device dict with the fields the code reads.

    Returns:
        A device dict suitable for ``_set_supported_webhooks``.
    """
    return {
        "Index": index,
        "Name": name,
        "Protocol": "RPC",
        "Simulate": False,
        "Online": online,
        "WebhookInstallPending": False,
        "SupportedWebhooks": [],
    }


def _component(device_index: int) -> dict:
    """Build a minimal component dict attached to a device.

    Returns:
        A component dict with just the ``DeviceIndex`` link.
    """
    return {"DeviceIndex": device_index}


# ── (a) initialize_settings gating ────────────────────────────────────────────

def test_initialize_settings_skips_webhooks_when_disabled(monkeypatch):
    """Both webhook methods are skipped when webhooks are disabled, called when enabled."""
    provider = ShellyProvider(logger, threading.Event())
    calls: list[str] = []

    monkeypatch.setattr(
        provider,
        "_add_devices_from_config",
        lambda cfg: setattr(provider, "webhook_enabled", bool(cfg.get("enabled"))),
    )
    monkeypatch.setattr(provider, "is_device_online", lambda *_a, **_k: True)
    monkeypatch.setattr(provider, "refresh_all_device_statuses", lambda: None)
    monkeypatch.setattr(provider, "_set_supported_webhooks", lambda *_a, **_k: calls.append("list"))
    monkeypatch.setattr(provider, "_install_webhooks", lambda *_a, **_k: calls.append("install"))

    provider.initialize_settings({"enabled": False})
    assert calls == []

    provider.initialize_settings({"enabled": True})
    assert calls == ["list", "install"]


# ── (c) failures are non-fatal ────────────────────────────────────────────────

def test_oversized_response_minus_113_is_non_fatal():
    """A device returning -113 is logged and skipped, not fatal."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "EMG3")]
    provider._inputs = [_component(0)]  # controllable → call attempted

    def _boom(device: dict, _payload: dict) -> tuple[bool, dict]:
        msg = (
            f"RPC {device['Name']} error: Internal error: Response bigger than 2000!! "
            f"(code {RPC_RESPONSE_TOO_LARGE_CODE})"
        )
        raise RuntimeError(msg)

    provider._rpc_request = _boom

    provider._set_supported_webhooks()  # must not raise
    assert provider._devices[0]["SupportedWebhooks"] == []


def test_failure_logs_and_continues_to_next_device():
    """A timeout on one device doesn't stop enumeration of the next device."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "Bad"), _device(1, "Good")]
    provider._inputs = [_component(0), _component(1)]

    def _rpc(device: dict, _payload: dict) -> tuple[bool, dict]:
        if device["Index"] == 0:
            msg = "RPC timeout"
            raise TimeoutError(msg)
        return True, {"types": {"switch.on": {}}}

    provider._rpc_request = _rpc

    provider._set_supported_webhooks()
    assert provider._devices[0]["SupportedWebhooks"] == []
    assert provider._devices[1]["SupportedWebhooks"] == [{"name": "switch.on"}]


def test_generic_runtime_error_is_non_fatal():
    """A non-113 RuntimeError from ListSupported is logged, not re-raised."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "Switch")]
    provider._outputs = [_component(0)]

    def _boom(_device: dict, _payload: dict) -> tuple[bool, dict]:
        msg = "RPC Switch error: Something else (code -103)"
        raise RuntimeError(msg)

    provider._rpc_request = _boom

    provider._set_supported_webhooks()
    assert provider._devices[0]["SupportedWebhooks"] == []


# ── (b) meter-only devices skip the call ──────────────────────────────────────

def test_meter_only_device_skips_listsupported():
    """A device with only meter components never calls Webhook.ListSupported."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "EMG3")]
    provider._meters = [_component(0)]  # meter only
    calls: list[str] = []

    def _rpc(_device: dict, payload: dict) -> tuple[bool, dict]:
        calls.append(payload["method"])
        return True, {"types": {}}

    provider._rpc_request = _rpc

    provider._set_supported_webhooks()
    assert calls == []
    assert provider._devices[0]["SupportedWebhooks"] == []


def test_device_with_input_calls_listsupported():
    """A device owning an input still enumerates its supported webhooks."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "Switch")]
    provider._inputs = [_component(0)]
    calls: list[str] = []

    def _rpc(_device: dict, payload: dict) -> tuple[bool, dict]:
        calls.append(payload["method"])
        return True, {"types": {"input.toggle_on": {}}}

    provider._rpc_request = _rpc

    provider._set_supported_webhooks()
    assert calls == ["Webhook.ListSupported"]
    assert provider._devices[0]["SupportedWebhooks"] == [{"name": "input.toggle_on"}]


# ── success path preserves attrs ──────────────────────────────────────────────

def test_success_path_populates_supported_webhooks_with_attrs():
    """A normal types payload still populates SupportedWebhooks, attrs included."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "Switch")]
    provider._outputs = [_component(0)]

    types = {
        "switch.on": {"attrs": [{"name": "id"}]},
        "switch.off": {},
    }

    def _rpc(_device: dict, _payload: dict) -> tuple[bool, dict]:
        return True, {"types": types}

    provider._rpc_request = _rpc

    provider._set_supported_webhooks()
    assert provider._devices[0]["SupportedWebhooks"] == [
        {"name": "switch.on", "attrs": [{"name": "id"}]},
        {"name": "switch.off"},
    ]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
