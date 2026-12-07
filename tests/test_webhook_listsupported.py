"""Tests for supported-webhook enumeration robustness (issue #8).

A Shelly firmware upgrade on Gen3 energy meters (e.g. ``ShellyEMG3``) made
``Webhook.ListSupported`` responses exceed the device's 2000-byte RPC limit,
so the device replies ``-113 "Response bigger than 2000!!"``. Previously
``_set_supported_webhooks()`` re-raised that as fatal, crashing the host app
even when webhooks were disabled.

These tests cover:

* ``initialize_settings`` only touches webhook methods when webhooks are enabled;
* the enumeration is skipped for meter-only devices;
* enumeration prefers the paginated ``Webhook.ListAllSupported`` and falls back
  to the deprecated ``Webhook.ListSupported`` only when the device doesn't
  support the newer method;
* any enumeration failure (``-113``, timeout, …) is logged and non-fatal, and
  the loop continues to the next device.
"""
# ruff: noqa: SLF001  (these tests deliberately exercise provider internals)

import threading

import pytest
from sc_fixtures import logger

from sc_smart_device.providers.shelly_provider import (
    RPC_METHOD_NOT_FOUND_CODE,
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


class _FakeRpc:
    """Scriptable stand-in for ``ShellyProvider._rpc_request``.

    ``Webhook.ListAllSupported`` is served (with ``offset`` pagination) from
    ``listall`` unless ``listall_error`` is set, in which case that exception is
    raised. ``Webhook.ListSupported`` is served from the ``listsupported`` dict
    unless ``listsupported_error`` is set.
    """

    def __init__(
        self,
        *,
        listall: list[dict] | None = None,
        listall_error: Exception | None = None,
        listsupported: dict | None = None,
        listsupported_error: Exception | None = None,
        page_size: int = 100,
    ) -> None:
        self.calls: list[str] = []
        self.offsets: list[int] = []
        self._listall = listall
        self._listall_error = listall_error
        self._listsupported = listsupported
        self._listsupported_error = listsupported_error
        self._page_size = page_size

    def __call__(self, _device: dict, payload: dict) -> tuple[bool, dict]:
        method = payload["method"]
        self.calls.append(method)
        if method == "Webhook.ListAllSupported":
            if self._listall_error is not None:
                raise self._listall_error
            offset = payload["params"]["offset"]
            self.offsets.append(offset)
            entries = self._listall or []
            chunk = entries[offset : offset + self._page_size]
            return True, {"types": chunk, "offset": offset, "total": len(entries)}
        if method == "Webhook.ListSupported":
            if self._listsupported_error is not None:
                raise self._listsupported_error
            return True, {"types": self._listsupported or {}}
        msg = f"unexpected RPC method {method!r}"
        raise AssertionError(msg)


def _no_handler_error(method: str = "Webhook.ListAllSupported") -> RuntimeError:
    """Build the RuntimeError a device raises for an unknown method.

    Returns:
        A RuntimeError mirroring ``_rpc_request``'s "No handler" text.
    """
    return RuntimeError(f"RPC X error: No handler for {method} (code {RPC_METHOD_NOT_FOUND_CODE})")


def _too_large_error(_method: str) -> RuntimeError:
    """Build the RuntimeError a device raises for an oversized response.

    Args:
        _method: The RPC method name (for call-site readability only).

    Returns:
        A RuntimeError mirroring ``_rpc_request``'s ``-113`` text.
    """
    return RuntimeError(
        f"RPC X error: Internal error: Response bigger than 2000!! (code {RPC_RESPONSE_TOO_LARGE_CODE})"
    )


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


# ── ListAllSupported (preferred path) ─────────────────────────────────────────

def test_listallsupported_success_does_not_call_deprecated_method():
    """A device supporting ListAllSupported never calls the deprecated method."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "Switch")]
    provider._inputs = [_component(0)]
    rpc = _FakeRpc(listall=[{"switch.on": {}}, {"switch.off": {"attrs": [{"name": "id"}]}}])
    provider._rpc_request = rpc

    provider._set_supported_webhooks()
    assert rpc.calls == ["Webhook.ListAllSupported"]
    assert provider._devices[0]["SupportedWebhooks"] == [
        {"name": "switch.on"},
        {"name": "switch.off", "attrs": [{"name": "id"}]},
    ]


def test_listallsupported_paginates_through_offset():
    """Enumeration follows offset/total until every event type is collected."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "Switch")]
    provider._outputs = [_component(0)]
    entries = [{f"event.{i}": {}} for i in range(5)]
    rpc = _FakeRpc(listall=entries, page_size=2)
    provider._rpc_request = rpc

    provider._set_supported_webhooks()
    assert rpc.offsets == [0, 2, 4]  # three pages of 2, 2, 1
    assert provider._devices[0]["SupportedWebhooks"] == [{"name": f"event.{i}"} for i in range(5)]


# ── Fallback to the deprecated method ─────────────────────────────────────────

def test_falls_back_to_listsupported_when_method_unknown():
    """A 'No handler' (404) response falls back to the deprecated ListSupported."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "OldSwitch")]
    provider._inputs = [_component(0)]
    rpc = _FakeRpc(
        listall_error=_no_handler_error(),
        listsupported={"input.toggle_on": {}, "input.toggle_off": {}},
    )
    provider._rpc_request = rpc

    provider._set_supported_webhooks()
    assert rpc.calls == ["Webhook.ListAllSupported", "Webhook.ListSupported"]
    assert provider._devices[0]["SupportedWebhooks"] == [
        {"name": "input.toggle_on"},
        {"name": "input.toggle_off"},
    ]


def test_fallback_listsupported_minus_113_is_non_fatal():
    """If the fallback ListSupported overflows (-113) it is logged, not fatal."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "EMG3")]
    provider._inputs = [_component(0)]
    rpc = _FakeRpc(
        listall_error=_no_handler_error(),
        listsupported_error=_too_large_error("Webhook.ListSupported"),
    )
    provider._rpc_request = rpc

    provider._set_supported_webhooks()  # must not raise
    assert rpc.calls == ["Webhook.ListAllSupported", "Webhook.ListSupported"]
    assert provider._devices[0]["SupportedWebhooks"] == []


# ── Failures of the preferred method are non-fatal (no fallback) ──────────────

def test_listallsupported_minus_113_is_non_fatal_without_fallback():
    """A -113 from ListAllSupported is skipped; no fallback to the deprecated method."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "EMG3")]
    provider._inputs = [_component(0)]
    rpc = _FakeRpc(listall_error=_too_large_error("Webhook.ListAllSupported"))
    provider._rpc_request = rpc

    provider._set_supported_webhooks()  # must not raise
    assert rpc.calls == ["Webhook.ListAllSupported"]  # no fallback
    assert provider._devices[0]["SupportedWebhooks"] == []


def test_timeout_is_non_fatal_and_continues_to_next_device():
    """A timeout on one device doesn't stop enumeration of the next device."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "Bad"), _device(1, "Good")]
    provider._inputs = [_component(0), _component(1)]

    def _rpc(device: dict, payload: dict) -> tuple[bool, dict]:
        if device["Index"] == 0:
            msg = "RPC timeout"
            raise TimeoutError(msg)
        offset = payload["params"]["offset"]
        return True, {"types": [{"switch.on": {}}], "offset": offset, "total": 1}

    provider._rpc_request = _rpc

    provider._set_supported_webhooks()
    assert provider._devices[0]["SupportedWebhooks"] == []
    assert provider._devices[1]["SupportedWebhooks"] == [{"name": "switch.on"}]


def test_generic_runtime_error_is_non_fatal():
    """A non-404, non-113 RuntimeError is logged, not re-raised, and doesn't fall back."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "Switch")]
    provider._outputs = [_component(0)]
    rpc = _FakeRpc(listall_error=RuntimeError("RPC Switch error: Something else (code -103)"))
    provider._rpc_request = rpc

    provider._set_supported_webhooks()
    assert rpc.calls == ["Webhook.ListAllSupported"]  # no fallback on a generic error
    assert provider._devices[0]["SupportedWebhooks"] == []


# ── (b) meter-only devices skip the call ──────────────────────────────────────

def test_meter_only_device_skips_enumeration():
    """A device with only meter components never calls any Webhook.List* method."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "EMG3")]
    provider._meters = [_component(0)]  # meter only
    rpc = _FakeRpc(listall=[{"em1.current_change": {}}])
    provider._rpc_request = rpc

    provider._set_supported_webhooks()
    assert rpc.calls == []
    assert provider._devices[0]["SupportedWebhooks"] == []


def test_device_with_input_enumerates():
    """A device owning an input still enumerates its supported webhooks."""
    provider = ShellyProvider(logger, threading.Event())
    provider._devices = [_device(0, "Switch")]
    provider._inputs = [_component(0)]
    rpc = _FakeRpc(listall=[{"input.toggle_on": {}}])
    provider._rpc_request = rpc

    provider._set_supported_webhooks()
    assert rpc.calls == ["Webhook.ListAllSupported"]
    assert provider._devices[0]["SupportedWebhooks"] == [{"name": "input.toggle_on"}]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
