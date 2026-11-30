"""Tests for per-probe MinTemp/MaxTemp boundary filtering (issue #7).

Covers the pure boundary helpers, the provider-level filtering behaviour on
both the Shelly and Tasmota providers (including LastReadingTime handling for
rejected readings), and the ``MinTemp < MaxTemp`` config validation error.
"""
# ruff: noqa: SLF001  # tests intentionally exercise provider-internal helpers

import pytest
from sc_fixtures import logger

from sc_smart_device.providers.shelly_provider import ShellyProvider
from sc_smart_device.providers.tasmota_provider import TasmotaProvider
from sc_smart_device.providers.temp_bounds import is_temp_in_bounds, temp_bounds_error

# ── Pure boundary check: is_temp_in_bounds ────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "min_temp", "max_temp", "expected"),
    [
        # Above max → rejected
        (90.0, 0.0, 70.0, False),
        # Below min → rejected
        (-10.0, 0.0, 70.0, False),
        # Within range → accepted
        (25.0, 0.0, 70.0, True),
        # Only max set — above, at, and below the boundary
        (90.0, None, 70.0, False),
        (70.0, None, 70.0, True),   # equal to max is in bounds (strict >)
        (25.0, None, 70.0, True),
        # Only min set — below, at, and above the boundary
        (-5.0, 0.0, None, False),
        (0.0, 0.0, None, True),     # equal to min is in bounds (strict <)
        (25.0, 0.0, None, True),
        # Neither set → always accepted
        (1000.0, None, None, True),
        (-1000.0, None, None, True),
        # None reading is never constrained
        (None, 0.0, 70.0, True),
        (None, None, None, True),
    ],
)
def test_is_temp_in_bounds(raw, min_temp, max_temp, expected):
    """is_temp_in_bounds applies strict, independent, optional boundaries."""
    assert is_temp_in_bounds(raw, min_temp, max_temp) is expected


# ── Config validation: temp_bounds_error ──────────────────────────────────────


@pytest.mark.parametrize(
    ("min_temp", "max_temp"),
    [
        (None, None),   # neither set
        (0.0, None),    # only min
        (None, 70.0),   # only max
        (0.0, 70.0),    # min < max
        (-20.0, 0.0),   # min < max (negatives)
    ],
)
def test_temp_bounds_error_valid(min_temp, max_temp):
    """Valid or absent boundaries produce no error."""
    assert temp_bounds_error(min_temp, max_temp, "Roof") is None


@pytest.mark.parametrize(
    ("min_temp", "max_temp"),
    [
        (70.0, 10.0),   # min > max
        (70.0, 70.0),   # min == max (must be strictly less)
    ],
)
def test_temp_bounds_error_invalid(min_temp, max_temp):
    """MinTemp must be strictly less than MaxTemp when both are set."""
    message = temp_bounds_error(min_temp, max_temp, "Roof")
    assert message is not None
    assert "Roof" in message
    assert "must be less than" in message


# ── Provider helpers ──────────────────────────────────────────────────────────


def _make_probe(min_temp=None, max_temp=None, last_reading=None):
    return {
        "Name": "Roof",
        "MinTemp": min_temp,
        "MaxTemp": max_temp,
        "Temperature": None,
        "LastReadingTime": last_reading,
    }


def test_shelly_store_reading_within_bounds():
    """An in-range reading sets Temperature and refreshes LastReadingTime."""
    provider = ShellyProvider(logger)
    probe = _make_probe(min_temp=0.0, max_temp=70.0)
    provider._store_probe_reading(probe, 25.0)
    assert probe["Temperature"] == 25.0
    assert probe["LastReadingTime"] is not None


def test_shelly_store_reading_above_max_rejected():
    """An above-max reading yields None and leaves LastReadingTime untouched."""
    provider = ShellyProvider(logger)
    probe = _make_probe(min_temp=0.0, max_temp=70.0, last_reading="PRIOR")
    provider._store_probe_reading(probe, 90.0)
    assert probe["Temperature"] is None
    assert probe["LastReadingTime"] == "PRIOR"


def test_shelly_store_reading_below_min_rejected():
    """A below-min reading yields None and leaves LastReadingTime untouched."""
    provider = ShellyProvider(logger)
    probe = _make_probe(min_temp=0.0, max_temp=70.0, last_reading="PRIOR")
    provider._store_probe_reading(probe, -127.0)
    assert probe["Temperature"] is None
    assert probe["LastReadingTime"] == "PRIOR"


def test_shelly_store_reading_none_is_fresh_sample():
    """A genuine None reading (unavailable probe) still refreshes LastReadingTime."""
    provider = ShellyProvider(logger)
    probe = _make_probe(min_temp=0.0, max_temp=70.0)
    provider._store_probe_reading(probe, None)
    assert probe["Temperature"] is None
    assert probe["LastReadingTime"] is not None


def test_shelly_store_reading_no_bounds():
    """With no bounds configured, any reading is accepted."""
    provider = ShellyProvider(logger)
    probe = _make_probe()
    provider._store_probe_reading(probe, 123.0)
    assert probe["Temperature"] == 123.0
    assert probe["LastReadingTime"] is not None


def test_tasmota_bounded_reading():
    """Tasmota filters out-of-range readings and passes in-range ones through."""
    provider = TasmotaProvider(logger)
    probe = _make_probe(min_temp=0.0, max_temp=70.0)
    assert provider._bounded_probe_reading(probe, 25.0) == 25.0
    assert provider._bounded_probe_reading(probe, 85.0) is None
    assert provider._bounded_probe_reading(probe, -127.0) is None


# ── Provider config validation ────────────────────────────────────────────────


def _bad_bounds_settings(model):
    return {
        "PingAllowed": False,
        "Devices": [
            {
                "Name": "Bounds Device",
                "Model": model,
                "Hostname": "192.168.1.99",
                "TempProbes": [{"Name": "Roof", "MinTemp": 70.0, "MaxTemp": 10.0}],
            }
        ],
    }


def test_shelly_rejects_invalid_bounds():
    """Loading a Shelly probe with MinTemp >= MaxTemp raises RuntimeError."""
    provider = ShellyProvider(logger)
    with pytest.raises(RuntimeError, match="must be less than"):
        provider._add_devices_from_config(_bad_bounds_settings("Shelly2PMG3"))


def test_tasmota_rejects_invalid_bounds():
    """Loading a Tasmota probe with MinTemp >= MaxTemp raises RuntimeError."""
    provider = TasmotaProvider(logger)
    with pytest.raises(RuntimeError, match="must be less than"):
        provider._add_devices_from_config(_bad_bounds_settings("Tasmota"))
