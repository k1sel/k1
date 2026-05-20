"""
RSSI measurement collection helpers.

Supports three collection methods:
  1. Manual entry (walk around, enter coordinates + dBm from phone)
  2. macOS airport utility (automatic RSSI from current position)
  3. Router SSH (wl rssi of YOUR device MAC as seen from router — proxy measure)

macOS airport command:
  /System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport -I

This gives your Mac's received signal strength from the current AP.
Walk to each grid point, run the command, and record the value.
"""

from __future__ import annotations

import logging
import re
import subprocess
from datetime import datetime
from typing import Optional

from models import RSSIMeasurement

logger = logging.getLogger(__name__)

# Path to macOS airport utility
_AIRPORT = (
    "/System/Library/PrivateFrameworks/Apple80211.framework"
    "/Versions/Current/Resources/airport"
)


def get_macos_rssi() -> Optional[int]:
    """
    Read current Wi-Fi RSSI on macOS using the airport utility.
    Returns dBm integer or None if not available.

    Note: The airport utility is a private framework tool.
    It works on macOS Ventura and earlier. On Sonoma+, it may
    require manual RSSI reading from System Information.
    """
    try:
        result = subprocess.run(
            [_AIRPORT, "-I"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return None
        for line in result.stdout.splitlines():
            # Look for: agrCtlRSSI: -62
            m = re.search(r'agrCtlRSSI:\s*(-?\d+)', line)
            if m:
                return int(m.group(1))
    except Exception as exc:
        logger.debug(f"airport utility failed: {exc}")
    return None


def collect_measurement_interactive(
    x: float,
    y: float,
    label: Optional[str] = None,
    source_mac: Optional[str] = None,
    rssi: Optional[int] = None,
) -> RSSIMeasurement:
    """
    Create a measurement, auto-reading RSSI from macOS airport if not provided.

    Args:
        x: X coordinate in meters (from apartment origin)
        y: Y coordinate in meters
        label: Optional location label (e.g., "bedroom", "kitchen")
        source_mac: Optional AP MAC address being measured
        rssi: Manually specified RSSI in dBm (overrides auto-detect)

    Returns:
        RSSIMeasurement ready for storage
    """
    if rssi is None:
        rssi = get_macos_rssi()
        if rssi is not None:
            logger.info(f"Auto-detected RSSI from macOS airport: {rssi} dBm")
        else:
            raise ValueError(
                "Could not auto-detect RSSI. Please provide --rssi manually.\n"
                "On macOS: run the airport utility directly:\n"
                f"  {_AIRPORT} -I | grep agrCtlRSSI\n"
                "On iPhone: use a Wi-Fi Analyzer app to get the dBm reading."
            )

    if not (-120 <= rssi <= 0):
        raise ValueError(f"RSSI value {rssi} dBm is out of expected range (-120 to 0 dBm)")

    return RSSIMeasurement(
        x=x,
        y=y,
        rssi=float(rssi),
        timestamp=datetime.now(),
        label=label,
        source_mac=source_mac,
    )


def get_macos_wifi_info() -> dict:
    """Return full Wi-Fi status from airport utility."""
    info = {}
    try:
        result = subprocess.run(
            [_AIRPORT, "-I"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return {}
        for line in result.stdout.splitlines():
            parts = line.strip().split(":", 1)
            if len(parts) == 2:
                key = parts[0].strip()
                val = parts[1].strip()
                info[key] = val
    except Exception:
        pass
    return info
