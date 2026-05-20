"""
Shared test fixtures and helpers.
"""

from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path
from typing import List

from models import Device, DeviceTrust, DeviceType, ScanResult


def make_trusted_device(
    mac: str = "aa:bb:cc:11:22:33",
    alias: str = "Test iPhone",
    device_type: DeviceType = DeviceType.PHONE,
    weight: int = 40,
    is_associated: bool = True,
    rssi: int = -55,
) -> Device:
    d = Device(mac=mac)
    d.alias = alias
    d.trust = DeviceTrust.TRUSTED
    d.device_type = device_type
    d.presence_weight = weight
    d.is_associated = is_associated
    d.rssi = rssi
    d.ip = "192.168.50.100"
    d.last_seen = datetime.now()
    d.first_seen = datetime.now()
    d.sources = ["dhcp", "arp", "wifi"] if is_associated else ["dhcp", "arp"]
    return d


def make_unknown_device(
    mac: str = "de:ad:be:ef:00:01",
    vendor: str = "Unknown Vendor",
    is_associated: bool = True,
) -> Device:
    d = Device(mac=mac)
    d.trust = DeviceTrust.UNKNOWN
    d.vendor = vendor
    d.is_associated = is_associated
    d.last_seen = datetime.now()
    d.first_seen = datetime.now()
    d.sources = ["arp", "wifi"] if is_associated else ["arp"]
    return d


def make_scan(
    devices: List[Device] = None,
    router_reachable: bool = True,
    uptime_seconds: int = 86400,
    source: str = "mock",
) -> ScanResult:
    return ScanResult(
        timestamp=datetime.now(),
        devices=devices or [],
        scan_duration_ms=150.0,
        router_reachable=router_reachable,
        source=source,
        router_uptime_seconds=uptime_seconds,
    )


def temp_db() -> "Database":
    """Create an in-memory / temp-file SQLite database for testing."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from storage.database import Database
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        return Database(f.name)
