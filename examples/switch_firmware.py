"""Example of reading device firmware information via SmartDeviceView."""
import platform
import sys

from sc_foundation import SCLogger
from switch_init import switch_init

from sc_smart_device import SCSmartDevice, SmartDeviceView

# ------- Uncomment the relevant section below to test different devices -------
# Test a Shelly switch (Gen2+ reports a firmware ID and update availability)
device_name = "Sydney Dev A"

# Test a Tasmota switch (reports the running firmware version only)
# device_name = "Tasmota01 Living Room"


def test_firmware(logger: SCLogger, smart_switch_control: SCSmartDevice) -> None:
    """Report the firmware status of a device using a SmartDeviceView.

    The running firmware version is captured during the device's first
    successful status poll (it only changes on reboot), while the
    update-availability fields are refreshed on every poll. Refresh the
    device, then take a fresh view to read the current values.

    Args:
        logger: The SCLogger instance for output.
        smart_switch_control: The initialised SCSmartDevice instance.
    """
    logger.log_message(f"Reading firmware information for device: {device_name}", "summary")

    # ── Refresh device state (mutable side), then take a frozen snapshot ──────
    try:
        device = smart_switch_control.get_device(device_name)
        if not smart_switch_control.get_device_status(device):
            logger.log_message(f"Device {device_name} is offline or not found.", "summary")
            return
    except RuntimeError as e:
        logger.log_message(f"Error getting status for device {device_name}: {e}", "error")
        sys.exit(1)
    except TimeoutError as e:
        logger.log_message(f"Timeout getting status for device {device_name}: {e}", "error")
        return

    view: SmartDeviceView = smart_switch_control.get_view()
    device_id = view.get_device_id(device_name)

    # ── Read the firmware fields from the view ────────────────────────────────
    firmware = view.get_device_firmware(device_id)
    firmware_id = view.get_device_firmware_id(device_id)

    logger.log_message(f"{device_name} running firmware: {firmware}", "summary")
    if firmware_id:
        logger.log_message(f"{device_name} firmware ID: {firmware_id}", "detailed")

    if view.get_device_update_available(device_id):
        available = view.get_device_available_firmware(device_id)
        logger.log_message(f"{device_name} has a firmware update available: {available}", "summary")
    else:
        logger.log_message(f"{device_name} firmware is up to date.", "summary")


def main() -> None:
    """Run the firmware information example."""
    print(f"Hello from switch_firmware running on {platform.system()}")

    try:
        _config, logger, smart_switch_control = switch_init()
    except RuntimeError as e:
        print(f"Initialization error: {e}", file=sys.stderr)
        sys.exit(1)

    test_firmware(logger, smart_switch_control)


if __name__ == "__main__":
    main()
