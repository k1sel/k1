"""
Mock collector for test / demo mode.

Simulates realistic router telemetry without requiring a real router.
Useful for:
  - Testing the presence engine and alert logic offline
  - CI/CD pipeline testing
  - Demonstrating the system to others

Usage:
  MOCK_MODE=true python main.py scan-now
  python main.py --mock scan-now
"""

from __future__ import annotations

import random
import time
from datetime import datetime
from typing import Dict, List, Optional

from collector.base import BaseCollector
from models import Device, DeviceTrust, DeviceType, ScanResult

# ── Simulated household devices ───────────────────────────────────────────────

_MOCK_TRUSTED = [
    {
        "mac": "aa:bb:cc:11:22:33",
        "hostname": "alexs-iphone",
        "vendor": "Apple, Inc.",
        "alias": "Alex iPhone",
        "device_type": DeviceType.PHONE,
        "presence_weight": 40,
        "base_rssi": -55,
    },
    {
        "mac": "aa:bb:cc:44:55:66",
        "hostname": "alexs-macbook-pro",
        "vendor": "Apple, Inc.",
        "alias": "Alex MacBook",
        "device_type": DeviceType.LAPTOP,
        "presence_weight": 30,
        "base_rssi": -48,
    },
    {
        "mac": "aa:bb:cc:77:88:99",
        "hostname": "alexs-apple-watch",
        "vendor": "Apple, Inc.",
        "alias": "Alex Watch",
        "device_type": DeviceType.WATCH,
        "presence_weight": 20,
        "base_rssi": -65,
    },
    {
        "mac": "aa:bb:cc:aa:bb:cc",
        "hostname": "alexs-ipad",
        "vendor": "Apple, Inc.",
        "alias": "Alex iPad",
        "device_type": DeviceType.TABLET,
        "presence_weight": 15,
        "base_rssi": -60,
    },
]

_MOCK_INFRASTRUCTURE = [
    {
        "mac": "11:22:33:44:55:00",
        "hostname": "smart-tv",
        "vendor": "Samsung Electronics",
        "alias": "Living Room TV",
        "device_type": DeviceType.TV,
        "presence_weight": 0,
        "base_rssi": -72,
    },
    {
        "mac": "11:22:33:44:55:01",
        "hostname": "roku-stick",
        "vendor": "Roku, Inc.",
        "alias": "Roku",
        "device_type": DeviceType.TV,
        "presence_weight": 0,
        "base_rssi": -68,
    },
]

_MOCK_UNKNOWN = [
    {
        "mac": "de:ad:be:ef:00:01",
        "hostname": None,
        "vendor": "Unknown",
        "base_rssi": -78,
    },
    {
        "mac": "de:ad:be:ef:00:02",
        "hostname": "android-neighbor",
        "vendor": "OnePlus Technology",
        "base_rssi": -82,
    },
]


class MockCollector(BaseCollector):
    """
    Simulates router telemetry.

    Supports two scenarios:
      'home'   — trusted devices present, apartment occupied
      'away'   — no trusted devices, apartment empty
      'mixed'  — some trusted devices present + unknown device
      'chaos'  — random state, simulates dynamic environment
    """

    def __init__(
        self,
        scenario: str = "home",
        rssi_noise: int = 5,
        drop_probability: float = 0.05,
    ):
        """
        Args:
            scenario: 'home' | 'away' | 'mixed' | 'chaos'
            rssi_noise: +/- dBm random noise to add to RSSI readings
            drop_probability: Chance (0.0-1.0) a device randomly drops off Wi-Fi
        """
        self.scenario = scenario
        self.rssi_noise = rssi_noise
        self.drop_probability = drop_probability
        self._scan_count = 0

    def is_available(self) -> bool:
        return True

    def close(self) -> None:
        pass

    def collect(self) -> ScanResult:
        start = time.monotonic()
        self._scan_count += 1
        now = datetime.now()
        devices: List[Device] = []

        scenario = self.scenario
        if scenario == "chaos":
            scenario = random.choice(["home", "away", "mixed"])

        # Infrastructure devices are always present
        for spec in _MOCK_INFRASTRUCTURE:
            d = self._make_device(spec, now, always_associated=True)
            devices.append(d)

        if scenario in ("home", "mixed"):
            for spec in _MOCK_TRUSTED:
                # phone + watch always home; laptop sometimes away
                force_away = (
                    spec["device_type"] == DeviceType.LAPTOP
                    and scenario == "mixed"
                    and random.random() < 0.4
                )
                if not force_away:
                    devices.append(self._make_device(spec, now))

        if scenario in ("mixed",):
            # Add one unknown device persisting on the network
            devices.append(self._make_device(_MOCK_UNKNOWN[0], now))

        # Occasionally add a transient unknown visitor
        if random.random() < 0.08:
            devices.append(self._make_device(_MOCK_UNKNOWN[1], now, rssi=-85))

        duration_ms = (time.monotonic() - start) * 1000 + random.uniform(80, 250)

        return ScanResult(
            timestamp=now,
            devices=devices,
            scan_duration_ms=duration_ms,
            router_reachable=True,
            source="mock",
            router_uptime_seconds=3600 * 24 * 3 + self._scan_count * 90,  # ~3 days
        )

    def _make_device(
        self,
        spec: Dict,
        now: datetime,
        always_associated: bool = False,
        rssi: Optional[int] = None,
    ) -> Device:
        d = Device(mac=spec["mac"])
        d.hostname = spec.get("hostname")
        d.vendor = spec.get("vendor")
        d.alias = spec.get("alias")
        d.device_type = spec.get("device_type", DeviceType.UNKNOWN)
        d.presence_weight = spec.get("presence_weight", 0)
        d.last_seen = now
        d.first_seen = now

        # Is this device actively on Wi-Fi?
        drop = not always_associated and random.random() < self.drop_probability
        d.is_associated = not drop

        if d.is_associated:
            base = rssi if rssi is not None else spec.get("base_rssi", -65)
            noise = random.randint(-self.rssi_noise, self.rssi_noise)
            d.rssi = max(-100, min(-20, base + noise))
            d.sources = ["dhcp", "arp", "wifi"]
        else:
            d.sources = ["dhcp", "arp"]

        if spec.get("alias"):
            d.trust = DeviceTrust.TRUSTED

        return d
