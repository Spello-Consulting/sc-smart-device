"""Unreachable Tasmota device tests (LightingControl issue 31).

A Tasmota device that times out must be marked offline, not raise out of
``SCSmartDevice.__init__()`` or stop the other devices from being refreshed.
"""

import threading
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest
import requests
from sc_foundation import SCCommon

from sc_smart_device import SCSmartDevice, SmartDeviceWorker

_DEAD_HOST = "192.0.2.1"
_LIVE_HOST = "192.0.2.2"


class FakeNetwork:
    """Stands in for ICMP and HTTP, with per-host failures."""

    def __init__(self) -> None:
        self.http_errors: dict[str, type[Exception]] = {}
        self.ping_failures: set[str] = set()
        self.requested_hosts: list[str] = []

    def ping(self, host: str, _timeout: int = 1) -> bool:
        """Answer a ping.

        Returns:
            True unless ``host`` is configured to fail.
        """
        return host not in self.ping_failures

    def get(self, url: str, timeout: float | None = None) -> MagicMock:  # noqa: ARG002
        """Answer a Tasmota status request, or raise the host's configured error.

        Returns:
            A mock response reporting that the output is on.
        """
        host = url.split("/")[2].split(":")[0]
        self.requested_hosts.append(host)
        if host in self.http_errors:
            raise self.http_errors[host]
        response = MagicMock()
        response.json.return_value = {"StatusSTS": {"POWER": "ON"}}
        return response


@pytest.fixture
def network() -> Iterator[FakeNetwork]:
    """Replace ping and HTTP with a FakeNetwork.

    Yields:
        The fake network, with every host reachable.
    """
    fake = FakeNetwork()
    with patch.object(requests, "get", fake.get), patch.object(SCCommon, "ping_host", fake.ping):
        yield fake


def _make_devices(logger: MagicMock, *, ping_allowed: bool = True, expect_offline: bool = True) -> SCSmartDevice:
    """Build an SCSmartDevice with one device on each test host.

    Returns:
        The initialised SCSmartDevice.
    """
    return SCSmartDevice(logger, {
        "PingAllowed": ping_allowed,
        "Devices": [
            {
                "Name": name,
                "Model": "Tasmota",
                "Hostname": host,
                "ExpectOffline": expect_offline,
                "Outputs": [{"Name": f"{name} Light"}],
            }
            for name, host in (("Dead", _DEAD_HOST), ("Live", _LIVE_HOST))
        ],
    })


def _online(devices: SCSmartDevice) -> dict[str, bool]:
    """Return each device's online flag by name."""
    return {d["Name"]: d["Online"] for d in devices.devices}


def _logged_levels(logger: MagicMock) -> set[str]:
    """Return the set of levels that were logged."""
    return {call.args[1] for call in logger.log_message.call_args_list}


@pytest.mark.parametrize("error", [requests.exceptions.ConnectTimeout, requests.exceptions.ReadTimeout])
@pytest.mark.parametrize("ping_allowed", [True, False])
def test_startup_timeout_marks_device_offline(network: FakeNetwork, error: type[Exception], ping_allowed: bool):
    """A device that times out at startup is offline; later devices still initialise."""
    network.http_errors[_DEAD_HOST] = error
    devices = _make_devices(MagicMock(), ping_allowed=ping_allowed)
    assert _online(devices) == {"Dead": False, "Live": True}


def test_startup_skips_request_when_ping_fails(network: FakeNetwork):
    """No HTTP request is sent at startup to a device that failed its ping."""
    network.ping_failures.add(_DEAD_HOST)
    devices = _make_devices(MagicMock())
    assert network.requested_hosts == [_LIVE_HOST]
    assert _online(devices) == {"Dead": False, "Live": True}


@pytest.mark.parametrize("ping_fails", [True, False])
@pytest.mark.parametrize("expect_offline", [True, False])
def test_warning_only_when_offline_not_expected(network: FakeNetwork, expect_offline: bool, ping_fails: bool):
    """ExpectOffline suppresses the startup warning."""
    network.http_errors[_DEAD_HOST] = requests.exceptions.ConnectTimeout
    if ping_fails:
        network.ping_failures.add(_DEAD_HOST)
    logger = MagicMock()
    _make_devices(logger, expect_offline=expect_offline)
    assert ("warning" in _logged_levels(logger)) is not expect_offline


@pytest.mark.parametrize("expect_offline", [True, False])
def test_worker_tracks_device_dropping_out_and_returning(network: FakeNetwork, expect_offline: bool):
    """A mid-run timeout reports the device offline, and it recovers on a later refresh."""
    worker = SmartDeviceWorker(
        _make_devices(MagicMock(), expect_offline=expect_offline), MagicMock(), threading.Event()
    )

    def refresh() -> tuple[bool, bool, bool]:
        worker.reinitialise_settings()
        view = worker.get_latest_status()
        return (
            view.get_device_online(view.get_device_id("Dead")),
            view.get_output_state(view.get_output_id("Dead Light")),
            view.get_device_online(view.get_device_id("Live")),
        )

    assert refresh() == (True, True, True)
    network.http_errors[_DEAD_HOST] = requests.exceptions.ConnectTimeout
    assert refresh() == (False, False, True)
    network.http_errors.clear()
    assert refresh() == (True, True, True)


def test_device_offline_at_startup_recovers(network: FakeNetwork):
    """A device skipped at startup comes online at the next refresh."""
    network.ping_failures.add(_DEAD_HOST)
    worker = SmartDeviceWorker(_make_devices(MagicMock()), MagicMock(), threading.Event())
    network.ping_failures.clear()
    worker.reinitialise_settings()
    view = worker.get_latest_status()
    assert view.get_device_online(view.get_device_id("Dead"))
