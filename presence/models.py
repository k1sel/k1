"""
Shared data models for the apartment presence detection system.
All data is stored locally; no cloud dependencies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Dict, List, Optional


# ─── Enumerations ────────────────────────────────────────────────────────────


class PresenceStateEnum(str, Enum):
    OCCUPIED = "OCCUPIED"
    EMPTY = "EMPTY"
    UNKNOWN = "UNKNOWN"


class DeviceTrust(str, Enum):
    TRUSTED = "trusted"      # known, owned by household
    UNKNOWN = "unknown"      # not yet classified
    BLOCKED = "blocked"      # flagged as suspicious / unwanted alert


class DeviceType(str, Enum):
    PHONE = "phone"
    LAPTOP = "laptop"
    WATCH = "watch"
    TABLET = "tablet"
    TV = "tv"
    SMART_HOME = "smart_home"
    ROUTER = "router"
    PRINTER = "printer"
    GAME_CONSOLE = "game_console"
    OTHER = "other"
    UNKNOWN = "unknown"


class AlertSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class EventType(str, Enum):
    DEVICE_APPEARED = "device_appeared"
    DEVICE_DISAPPEARED = "device_disappeared"
    UNKNOWN_DEVICE = "unknown_device"
    UNKNOWN_DEVICE_PERSISTING = "unknown_device_persisting"
    OCCUPANCY_CHANGED = "occupancy_changed"
    NETWORK_ERROR = "network_error"
    NETWORK_RECOVERED = "network_recovered"
    ROUTER_REBOOTED = "router_rebooted"
    SCAN_COMPLETED = "scan_completed"


# ─── Core Data Models ─────────────────────────────────────────────────────────


def normalize_mac(mac: str) -> str:
    """Normalize MAC address to lowercase colon-separated format."""
    mac = mac.lower().strip()
    # Remove separators and reformat
    digits = re.sub(r'[^0-9a-f]', '', mac)
    if len(digits) != 12:
        raise ValueError(f"Invalid MAC address: {mac!r}")
    return ':'.join(digits[i:i+2] for i in range(0, 12, 2))


@dataclass
class Device:
    """Represents a network device observed on the LAN."""

    mac: str                                        # aa:bb:cc:dd:ee:ff (normalized)
    ip: Optional[str] = None                        # current IP address
    hostname: Optional[str] = None                  # DHCP hostname
    vendor: Optional[str] = None                    # OUI vendor lookup
    rssi: Optional[int] = None                      # dBm (negative; from router wl rssi)
    last_seen: Optional[datetime] = None
    first_seen: Optional[datetime] = None
    sources: List[str] = field(default_factory=list) # ['dhcp', 'arp', 'wifi']
    is_associated: bool = False                     # actively on Wi-Fi vs cached ARP

    # Classification (from known_devices.yaml or CLI)
    alias: Optional[str] = None
    owner: Optional[str] = None
    trust: DeviceTrust = DeviceTrust.UNKNOWN
    device_type: DeviceType = DeviceType.UNKNOWN

    # Presence weight: how much this device contributes to confidence
    # Set from known_devices.yaml; 0 for unknown devices
    presence_weight: int = 0

    def __post_init__(self):
        try:
            self.mac = normalize_mac(self.mac)
        except ValueError:
            pass  # keep raw if we can't normalize

    @property
    def display_name(self) -> str:
        return self.alias or self.hostname or self.vendor or self.mac

    @property
    def is_trusted(self) -> bool:
        return self.trust == DeviceTrust.TRUSTED

    def signal_quality(self) -> Optional[str]:
        """Human-readable signal quality from RSSI."""
        if self.rssi is None:
            return None
        if self.rssi >= -50:
            return "Excellent"
        if self.rssi >= -60:
            return "Good"
        if self.rssi >= -70:
            return "Fair"
        if self.rssi >= -80:
            return "Poor"
        return "Very Poor"


@dataclass
class ScanResult:
    """Result of a single router polling cycle."""

    timestamp: datetime
    devices: List[Device]
    scan_duration_ms: float
    router_reachable: bool
    source: str = "unknown"          # 'ssh', 'api', 'mock'
    error: Optional[str] = None
    router_uptime_seconds: Optional[int] = None

    @property
    def associated_count(self) -> int:
        return sum(1 for d in self.devices if d.is_associated)

    @property
    def total_count(self) -> int:
        return len(self.devices)


@dataclass
class PresenceState:
    """Result of the presence engine evaluation."""

    state: PresenceStateEnum
    confidence: int                          # 0 – 100
    reason: str
    trusted_present: List[str]               # MACs of trusted devices online
    unknown_present: List[str]               # MACs of unknown devices online
    timestamp: datetime
    previous_state: Optional[PresenceStateEnum] = None
    state_changed: bool = False

    @property
    def summary(self) -> str:
        icon = {"OCCUPIED": "🏠", "EMPTY": "🌙", "UNKNOWN": "❓"}[self.state.value]
        return f"{icon} {self.state.value} ({self.confidence}%)"


@dataclass
class AlertEvent:
    """An event that may trigger a notification."""

    event_type: EventType
    timestamp: datetime
    message: str
    data: Dict = field(default_factory=dict)
    severity: AlertSeverity = AlertSeverity.INFO

    def to_telegram_text(self) -> str:
        icons = {
            AlertSeverity.INFO: "ℹ️",
            AlertSeverity.WARNING: "⚠️",
            AlertSeverity.CRITICAL: "🚨",
        }
        icon = icons[self.severity]
        ts = self.timestamp.strftime("%H:%M:%S")
        return f"{icon} *{self.event_type.value.replace('_', ' ').title()}*\n{self.message}\n_at {ts}_"


@dataclass
class RSSIMeasurement:
    """A manually collected Wi-Fi signal measurement for heatmap generation."""

    x: float                          # meters from origin (floor plan coordinate)
    y: float
    rssi: float                       # dBm
    timestamp: datetime
    label: Optional[str] = None       # e.g. "bedroom", "kitchen corner"
    source_mac: Optional[str] = None  # which AP was measured (if multi-AP)
