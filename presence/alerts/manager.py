"""
Alert manager: orchestrates event detection and notification dispatch.

Compares consecutive scan results to generate AlertEvents:
  - Device appeared (known/trusted)
  - Device appeared (unknown)
  - Device disappeared (trusted)
  - Unknown device persisting
  - Occupancy changed
  - Network error / recovery
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict, List, Optional, Set

from models import (
    AlertEvent,
    AlertSeverity,
    Device,
    DeviceTrust,
    EventType,
    PresenceState,
    PresenceStateEnum,
    ScanResult,
)
from storage.database import Database

logger = logging.getLogger(__name__)


class AlertManager:
    """
    Stateful alert manager.
    Tracks previous scan state to detect transitions.
    Dispatches events to configured notifiers.
    """

    def __init__(
        self,
        db: Database,
        notifiers: Optional[list] = None,
        unknown_persist_minutes: int = 10,
        unknown_persist_alert_interval_minutes: int = 30,
    ):
        self.db = db
        self.notifiers = notifiers or []
        self.unknown_persist_minutes = unknown_persist_minutes
        self.unknown_persist_interval = unknown_persist_alert_interval_minutes * 60

        # State tracking
        self._previous_macs: Set[str] = set()
        self._previous_wifi_macs: Set[str] = set()
        self._previous_presence: Optional[PresenceStateEnum] = None
        self._unknown_first_seen: Dict[str, datetime] = {}  # mac → first seen
        self._unknown_last_alerted: Dict[str, float] = {}   # mac → monotonic timestamp
        self._network_was_down: bool = False

    # ── Main process loop ─────────────────────────────────────────────────────

    def process(
        self,
        scan: ScanResult,
        presence: PresenceState,
    ) -> List[AlertEvent]:
        """
        Given a new scan + presence evaluation, generate and dispatch alerts.
        Returns the list of AlertEvents generated.
        """
        events: List[AlertEvent] = []

        if not scan.router_reachable:
            events.extend(self._handle_network_error(scan))
        else:
            if self._network_was_down:
                events.extend(self._handle_network_recovery(scan))
            events.extend(self._detect_device_changes(scan))
            events.extend(self._detect_unknown_persistence(scan))
            events.extend(self._detect_occupancy_change(presence))
            self._network_was_down = False

        # Persist and dispatch
        for event in events:
            mac = event.data.get("mac")
            ip = event.data.get("ip")
            self.db.log_event(event, mac=mac, ip=ip)

        self._dispatch(events)

        # Update state for next cycle
        self._previous_macs = {d.mac for d in scan.devices}
        self._previous_wifi_macs = {d.mac for d in scan.devices if d.is_associated}
        self._previous_presence = presence.state

        return events

    # ── Event generators ──────────────────────────────────────────────────────

    def _detect_device_changes(self, scan: ScanResult) -> List[AlertEvent]:
        events = []
        current_macs = {d.mac for d in scan.devices}
        current_wifi_macs = {d.mac for d in scan.devices if d.is_associated}
        device_map: Dict[str, Device] = {d.mac: d for d in scan.devices}

        # ── Appeared ──────────────────────────────────────────────────────────
        appeared = current_wifi_macs - self._previous_wifi_macs
        for mac in appeared:
            device = device_map[mac]
            if device.trust == DeviceTrust.TRUSTED:
                events.append(AlertEvent(
                    event_type=EventType.DEVICE_APPEARED,
                    timestamp=scan.timestamp,
                    message=f"{device.display_name} connected to network",
                    severity=AlertSeverity.INFO,
                    data={
                        "mac": mac,
                        "ip": device.ip,
                        "device_name": device.display_name,
                        "rssi": device.rssi,
                    },
                ))
            else:
                # Unknown device appeared
                self._unknown_first_seen.setdefault(mac, scan.timestamp)
                events.append(AlertEvent(
                    event_type=EventType.UNKNOWN_DEVICE,
                    timestamp=scan.timestamp,
                    message=(
                        f"Unknown device joined network\n"
                        f"MAC: {mac} | IP: {device.ip or '?'} | "
                        f"Vendor: {device.vendor or 'Unknown'}"
                    ),
                    severity=AlertSeverity.WARNING,
                    data={
                        "mac": mac,
                        "ip": device.ip,
                        "device_name": device.vendor or "Unknown Device",
                        "vendor": device.vendor,
                        "rssi": device.rssi,
                    },
                ))

        # ── Departed ──────────────────────────────────────────────────────────
        departed_wifi = self._previous_wifi_macs - current_wifi_macs
        for mac in departed_wifi:
            db_device = self.db.get_device(mac)
            if db_device and db_device.trust == DeviceTrust.TRUSTED:
                events.append(AlertEvent(
                    event_type=EventType.DEVICE_DISAPPEARED,
                    timestamp=scan.timestamp,
                    message=f"{db_device.display_name} left the network",
                    severity=AlertSeverity.INFO,
                    data={
                        "mac": mac,
                        "device_name": db_device.display_name,
                    },
                ))

        # Clean up unknown tracking for devices that left
        for mac in list(self._unknown_first_seen.keys()):
            if mac not in current_macs:
                self._unknown_first_seen.pop(mac, None)
                self._unknown_last_alerted.pop(mac, None)

        return events

    def _detect_unknown_persistence(self, scan: ScanResult) -> List[AlertEvent]:
        import time
        events = []
        now_mono = time.monotonic()

        for device in scan.devices:
            if device.trust == DeviceTrust.TRUSTED:
                continue
            if not device.is_associated:
                continue

            first_seen = self._unknown_first_seen.get(device.mac)
            if not first_seen:
                continue

            minutes = int((scan.timestamp - first_seen).total_seconds() / 60)
            if minutes < self.unknown_persist_minutes:
                continue

            # Check alert rate limit
            last_alerted = self._unknown_last_alerted.get(device.mac, 0)
            if now_mono - last_alerted < self.unknown_persist_interval:
                continue

            self._unknown_last_alerted[device.mac] = now_mono
            events.append(AlertEvent(
                event_type=EventType.UNKNOWN_DEVICE_PERSISTING,
                timestamp=scan.timestamp,
                message=(
                    f"Unknown device has been on the network for {minutes} minutes\n"
                    f"MAC: {device.mac} | IP: {device.ip or '?'} | "
                    f"Vendor: {device.vendor or 'Unknown'}"
                ),
                severity=AlertSeverity.WARNING,
                data={
                    "mac": device.mac,
                    "ip": device.ip,
                    "device_name": device.vendor or "Unknown Device",
                    "minutes_online": minutes,
                    "vendor": device.vendor,
                },
            ))

        return events

    def _detect_occupancy_change(self, presence: PresenceState) -> List[AlertEvent]:
        if not presence.state_changed or self._previous_presence is None:
            return []

        old = self._previous_presence.value
        new = presence.state.value

        state_icons = {
            "OCCUPIED": "🏠",
            "EMPTY": "🌙",
            "UNKNOWN": "❓",
        }

        message = (
            f"Apartment is now {state_icons.get(new, '')} {new}\n"
            f"(was {state_icons.get(old, '')} {old})\n"
            f"Confidence: {presence.confidence}%"
        )
        severity = (
            AlertSeverity.INFO
            if new in ("OCCUPIED", "EMPTY")
            else AlertSeverity.WARNING
        )
        return [
            AlertEvent(
                event_type=EventType.OCCUPANCY_CHANGED,
                timestamp=presence.timestamp,
                message=message,
                severity=severity,
                data={
                    "old_state": old,
                    "new_state": new,
                    "confidence": presence.confidence,
                },
            )
        ]

    def _handle_network_error(self, scan: ScanResult) -> List[AlertEvent]:
        if self._network_was_down:
            return []  # already alerted
        self._network_was_down = True
        return [
            AlertEvent(
                event_type=EventType.NETWORK_ERROR,
                timestamp=scan.timestamp,
                message=f"Router unreachable: {scan.error or 'connection failed'}",
                severity=AlertSeverity.WARNING,
                data={"error": scan.error},
            )
        ]

    def _handle_network_recovery(self, scan: ScanResult) -> List[AlertEvent]:
        self._network_was_down = False
        return [
            AlertEvent(
                event_type=EventType.NETWORK_RECOVERED,
                timestamp=scan.timestamp,
                message="Router connection restored",
                severity=AlertSeverity.INFO,
                data={},
            )
        ]

    # ── Dispatch ──────────────────────────────────────────────────────────────

    def _dispatch(self, events: List[AlertEvent]) -> None:
        for event in events:
            for notifier in self.notifiers:
                try:
                    notifier.send_alert(event)
                except Exception as exc:
                    logger.error(
                        f"Notifier {type(notifier).__name__} failed for "
                        f"{event.event_type.value}: {exc}"
                    )
