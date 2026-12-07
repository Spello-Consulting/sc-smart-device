# Example reading device firmware

Below is an example application that reads a device's firmware information —
the running version, and (for Shelly devices) whether a firmware update is
available. See the [Object Reference](../objects.md#devices) for the device
attributes and the [SmartDeviceView](../sc_smart_device_view.md) class for the
getters used here.

The running firmware version is captured during the device's first successful
status poll, since it only changes on reboot. The update-availability fields
(`UpdateAvailable` / `AvailableFirmware`) are refreshed on every poll, so
refresh the device and take a fresh view to read the current values. Tasmota
devices report the running version only; they have no update-availability API,
so `UpdateAvailable` is always `False`.

## Module to initialise the SCSmartDevice instance

See the [example config](../example_config.md) page for the YAML configuration used by this example.

```python
  {%
    include "../../examples/switch_init.py"
  %}
```

## Example application

```python
  {%
    include "../../examples/switch_firmware.py"
  %}
```
