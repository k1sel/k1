"""
Device Registry: merges live scan data with the known-devices database.

Responsibilities:
  1. Load known_devices.yaml configuration into SQLite on startup.
  2. Enrich scan results with alias/trust/weight from the database.
  3. Detect new unknown devices and flag them for alerting.
  4. Track which devices have been online continuously (for persistence alerts).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import yaml

from models import Device, DeviceTrust, DeviceType, ScanResult
from storage.database import Database

logger = logging.getLogger(__name__)


class DeviceRegistry:
    """
    Merges live scan data with the known-device registry.
    Acts as the single source of truth for device classification.
    """

    def __init__(self, db: Database, config_path: str = "config/known_devices.yaml"):
        self.db = db
        self.config_path = Path(config_path)
        self._load_known_devices()

    def _load_known_devices(self) -> None:
        """Seed the SQLite registry from known_devices.yaml."""
        if not self.config_path.exists():
            logger.info(
                f"known_devices.yaml not found at {self.config_path} — "
                "no pre-configured devices loaded"
            )
            return

        with open(self.config_path, "r") as f:
            config = yaml.safe_load(f) or {}

        devices = config.get("devices", [])
        loaded = 0
        for spec in devices:
            mac = spec.get("mac", "").lower().strip()
            if not mac:
                continue
            alias = spec.get("alias", "")
            owner = spec.get("owner")
            trust_str = spec.get("trust", "trusted").lower()
            try:
                trust = DeviceTrust(trust_str)
            except ValueError:
                trust = DeviceTrust.TRUSTED

            dtype_str = spec.get("device_type", "unknown").lower()
            try:
                device_type = DeviceType(dtype_str)
            except ValueError:
                device_type = DeviceType.UNKNOWN

            weight = int(spec.get("presence_weight", _default_weight(device_type)))
            notes = spec.get("notes")

            self.db.set_device_alias(
                mac=mac,
                alias=alias,
                owner=owner,
                trust=trust,
                device_type=device_type,
                presence_weight=weight,
                notes=notes,
            )
            loaded += 1

        logger.info(f"Loaded {loaded} known device(s) from {self.config_path}")

    # ── Enrichment ────────────────────────────────────────────────────────────

    def enrich(self, scan: ScanResult) -> ScanResult:
        """
        Enrich scan devices with registry data (alias, trust, weight).
        Also upserts each device into the database.
        Returns the same ScanResult object with enriched Device fields.
        """
        for device in scan.devices:
            # Persist device to DB (safe upsert — won't overwrite alias/trust)
            self.db.upsert_device(device)

            # Pull classification from DB
            db_device = self.db.get_device(device.mac)
            if db_device:
                device.alias = db_device.alias
                device.owner = db_device.owner
                device.trust = db_device.trust
                device.device_type = db_device.device_type
                device.presence_weight = db_device.presence_weight
                if db_device.first_seen and device.first_seen:
                    device.first_seen = min(db_device.first_seen, device.first_seen)

        return scan

    # ── New device detection ──────────────────────────────────────────────────

    def find_new_unknown_devices(
        self, scan: ScanResult, previous_macs: Set[str]
    ) -> List[Device]:
        """
        Return devices that:
          - Are unknown (not in registry or trust == 'unknown')
          - Were NOT seen in the previous scan (i.e., just appeared)
          - Are actively associated to Wi-Fi (not just a stale ARP entry)
        """
        new_unknowns = []
        for device in scan.devices:
            if device.trust != DeviceTrust.TRUSTED and device.is_associated:
                if device.mac not in previous_macs:
                    new_unknowns.append(device)
        return new_unknowns

    def find_persisting_unknowns(
        self,
        scan: ScanResult,
        first_seen_cache: Dict[str, datetime],
        persist_threshold_minutes: int = 10,
    ) -> List[Tuple[Device, int]]:
        """
        Return (device, minutes_online) for unknown devices that have been
        continuously on the network for longer than the threshold.
        """
        now = scan.timestamp
        result = []
        for device in scan.devices:
            if device.trust == DeviceTrust.TRUSTED:
                continue
            if not device.is_associated:
                continue
            first_seen = first_seen_cache.get(device.mac)
            if first_seen:
                minutes = int((now - first_seen).total_seconds() / 60)
                if minutes >= persist_threshold_minutes:
                    result.append((device, minutes))
        return result

    # ── Departure detection ───────────────────────────────────────────────────

    def find_departed_devices(
        self,
        previous_macs: Set[str],
        current_macs: Set[str],
        trusted_only: bool = True,
    ) -> List[str]:
        """Return MACs that were in previous scan but not current scan."""
        departed = previous_macs - current_macs
        if trusted_only:
            known = {d.mac for d in self.db.get_trusted_devices()}
            departed = departed & known
        return list(departed)

    # ── CLI helpers ───────────────────────────────────────────────────────────

    def mark_known(
        self,
        mac: str,
        alias: str,
        owner: Optional[str] = None,
        device_type: str = "unknown",
        presence_weight: Optional[int] = None,
        notes: Optional[str] = None,
    ) -> None:
        """Mark a MAC as trusted from CLI."""
        try:
            dtype = DeviceType(device_type.lower())
        except ValueError:
            dtype = DeviceType.UNKNOWN
        weight = presence_weight if presence_weight is not None else _default_weight(dtype)
        self.db.set_device_alias(
            mac=mac,
            alias=alias,
            owner=owner,
            trust=DeviceTrust.TRUSTED,
            device_type=dtype,
            presence_weight=weight,
            notes=notes,
        )
        logger.info(f"Marked {mac} as trusted: {alias!r} (weight={weight})")

    def mark_unknown(self, mac: str) -> None:
        """Reset a device back to unknown trust."""
        self.db.set_device_alias(
            mac=mac,
            alias="",
            trust=DeviceTrust.UNKNOWN,
            device_type=DeviceType.UNKNOWN,
            presence_weight=0,
        )
        logger.info(f"Reset {mac} to unknown")


def _default_weight(device_type: DeviceType) -> int:
    """Default presence weight by device type."""
    weights = {
        DeviceType.PHONE: 40,
        DeviceType.LAPTOP: 30,
        DeviceType.WATCH: 20,
        DeviceType.TABLET: 15,
        DeviceType.TV: 0,
        DeviceType.SMART_HOME: 0,
        DeviceType.ROUTER: 0,
        DeviceType.PRINTER: 0,
        DeviceType.GAME_CONSOLE: 0,
        DeviceType.OTHER: 5,
        DeviceType.UNKNOWN: 0,
    }
    return weights.get(device_type, 0)
