"""Per-probe temperature boundary helpers shared by all providers.

Temperature probes may declare optional ``MinTemp`` / ``MaxTemp`` boundaries in
config. A raw reading that falls strictly outside the configured range is
treated as invalid and discarded (the probe's temperature becomes ``None``),
filtering physically-impossible values at source — for example a DS18B20
power-on default of 85°C or a disconnected reading of -127°C — before they reach
downstream consumers that switch physical outputs.
"""

from __future__ import annotations


def temp_bounds_error(
    min_temp: float | None,
    max_temp: float | None,
    probe_name: str | None,
) -> str | None:
    """Validate a probe's ``MinTemp`` / ``MaxTemp`` configuration.

    Both boundaries are optional and independent. Only when both are set is the
    cross-field constraint checked: ``MinTemp`` must be strictly less than
    ``MaxTemp``.

    Args:
        min_temp: Configured lower boundary, or ``None`` if unset.
        max_temp: Configured upper boundary, or ``None`` if unset.
        probe_name: Probe name, used in the returned error message.

    Returns:
        An error message describing the invalid configuration, or ``None`` if
        the configuration is valid.
    """
    if min_temp is not None and max_temp is not None and min_temp >= max_temp:
        return (
            f"TempProbe {probe_name!r}: MinTemp ({min_temp}) must be less than "
            f"MaxTemp ({max_temp})."
        )
    return None


def is_temp_in_bounds(
    raw: float | None,
    min_temp: float | None,
    max_temp: float | None,
) -> bool:
    """Return whether a raw reading lies within the configured boundaries.

    A reading strictly greater than ``max_temp`` or strictly less than
    ``min_temp`` is out of bounds. A ``None`` reading, or an unset boundary,
    imposes no constraint.

    Args:
        raw: The raw temperature reading, or ``None`` if unavailable.
        min_temp: Configured lower boundary, or ``None`` if unset.
        max_temp: Configured upper boundary, or ``None`` if unset.

    Returns:
        ``True`` if the reading is within bounds (or cannot be constrained),
        ``False`` if it is strictly outside a configured boundary.
    """
    if raw is None:
        return True
    if max_temp is not None and raw > max_temp:
        return False
    return not (min_temp is not None and raw < min_temp)
