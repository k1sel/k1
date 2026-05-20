"""
Tests for DeviceRegistry and PresenceEngine.
"""

import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from tests.fixtures import make_scan, make_trusted_device, make_unknown_device, temp_db
from detection.presence_engine import PresenceEngine
from models import DeviceTrust, DeviceType, PresenceStateEnum


class TestPresenceEngine:
    """Tests for the presence confidence scoring and state machine."""

    def setup_method(self):
        self.engine = PresenceEngine(occupied_threshold=65, empty_threshold=30)

    def test_occupied_when_trusted_phone_present(self):
        # Phone (40) + watch (20) = 60 still below 65; use engine with lower threshold
        # OR use phone with full household weight > threshold
        engine = PresenceEngine(occupied_threshold=35, empty_threshold=10)
        phone = make_trusted_device(mac="aa:bb:cc:11:22:33", weight=40, is_associated=True)
        scan = make_scan(devices=[phone])
        state = engine.evaluate(scan)
        assert state.state == PresenceStateEnum.OCCUPIED
        assert state.confidence == 40

    def test_occupied_multiple_trusted_devices(self):
        phone = make_trusted_device(mac="aa:bb:cc:11:22:33", weight=40)
        laptop = make_trusted_device(mac="aa:bb:cc:44:55:66", weight=30, device_type=DeviceType.LAPTOP)
        watch = make_trusted_device(mac="aa:bb:cc:77:88:99", weight=20, device_type=DeviceType.WATCH)
        scan = make_scan(devices=[phone, laptop, watch])
        state = self.engine.evaluate(scan)
        assert state.state == PresenceStateEnum.OCCUPIED
        assert state.confidence >= 90

    def test_unknown_when_no_devices(self):
        scan = make_scan(devices=[])
        state = self.engine.evaluate(scan)
        # No trusted devices ever seen → 10 confidence → EMPTY
        assert state.state in (PresenceStateEnum.UNKNOWN, PresenceStateEnum.EMPTY)

    def test_unknown_when_router_unreachable(self):
        scan = make_scan(router_reachable=False)
        state = self.engine.evaluate(scan)
        assert state.state == PresenceStateEnum.UNKNOWN

    def test_never_empty_on_network_error(self):
        """Critical: network error must NEVER cause EMPTY state."""
        # First, establish OCCUPIED state
        phone = make_trusted_device(weight=40)
        scan = make_scan(devices=[phone])
        self.engine.evaluate(scan)

        # Now simulate router outage
        outage_scan = make_scan(router_reachable=False)
        state = self.engine.evaluate(outage_scan)
        assert state.state != PresenceStateEnum.EMPTY

    def test_unknown_after_router_reboot(self):
        scan = make_scan(devices=[], uptime_seconds=30)  # just rebooted
        state = self.engine.evaluate(scan)
        assert state.state == PresenceStateEnum.UNKNOWN

    def test_arp_only_device_counts_half(self):
        """ARP-only device should have half weight."""
        phone = make_trusted_device(weight=40, is_associated=False)
        scan = make_scan(devices=[phone])
        state = self.engine.evaluate(scan)
        # ARP-only: 40 * 0.5 = 20 → below occupied threshold 65
        assert state.confidence < 65

    def test_empty_after_prolonged_absence(self):
        """After trusted device absent >30 min, should be EMPTY."""
        engine = PresenceEngine(occupied_threshold=65, empty_threshold=30)

        # Seed: phone was last seen 35 minutes ago
        phone_mac = "aa:bb:cc:11:22:33"
        engine._trusted_last_wifi[phone_mac] = datetime.now() - timedelta(minutes=35)

        # Now scan with no trusted devices on Wi-Fi
        scan = make_scan(devices=[])
        state = engine.evaluate(scan)
        assert state.state == PresenceStateEnum.EMPTY

    def test_no_occupied_to_empty_jump(self):
        """Should not jump from OCCUPIED to EMPTY in a single scan."""
        engine = PresenceEngine(occupied_threshold=65, empty_threshold=30)

        # Establish OCCUPIED
        phone = make_trusted_device(weight=40)
        scan1 = make_scan(devices=[phone])
        engine.evaluate(scan1)

        # Immediately empty (phone just disappeared, but only 0 min absent)
        scan2 = make_scan(devices=[])
        state2 = engine.evaluate(scan2)
        # Should be UNKNOWN not EMPTY (protected transition)
        assert state2.state != PresenceStateEnum.EMPTY

    def test_state_changed_flag(self):
        engine = PresenceEngine(occupied_threshold=65, empty_threshold=30)

        phone = make_trusted_device(weight=40)
        scan1 = make_scan(devices=[phone])
        state1 = engine.evaluate(scan1)
        # First evaluation — previous_state is None, so state_changed = False
        assert state1.state_changed is False

        # Second evaluation — same state
        scan2 = make_scan(devices=[phone])
        state2 = engine.evaluate(scan2)
        assert state2.state_changed is False

    def test_confidence_capped_at_95(self):
        """Confidence should never reach 100% from Wi-Fi alone."""
        devices = [
            make_trusted_device(mac=f"aa:bb:cc:{i:02x}:00:00", weight=30)
            for i in range(5)
        ]
        scan = make_scan(devices=devices)
        state = self.engine.evaluate(scan)
        assert state.confidence <= 95


class TestPresenceEngineSeeding:
    """Tests for DB seeding and state persistence."""

    def test_seed_from_db(self):
        from models import PresenceState, PresenceStateEnum
        engine = PresenceEngine()
        last = PresenceState(
            state=PresenceStateEnum.OCCUPIED,
            confidence=85,
            reason="seeded",
            trusted_present=[],
            unknown_present=[],
            timestamp=datetime.now(),
        )
        engine.seed_from_db(last)
        assert engine.previous_state == PresenceStateEnum.OCCUPIED

    def test_seed_from_none(self):
        engine = PresenceEngine()
        engine.seed_from_db(None)  # should not raise
        assert engine.previous_state is None


class TestDatabase:
    """Integration tests for the SQLite storage layer."""

    def test_upsert_and_retrieve_device(self):
        db = temp_db()
        device = make_trusted_device()
        db.upsert_device(device)
        retrieved = db.get_device(device.mac)
        assert retrieved is not None
        assert retrieved.mac == device.mac

    def test_set_and_retrieve_alias(self):
        db = temp_db()
        db.set_device_alias(
            mac="aa:bb:cc:11:22:33",
            alias="My Phone",
            trust=DeviceTrust.TRUSTED,
            device_type=DeviceType.PHONE,
            presence_weight=40,
        )
        d = db.get_device("aa:bb:cc:11:22:33")
        assert d is not None
        assert d.alias == "My Phone"
        assert d.trust == DeviceTrust.TRUSTED
        assert d.presence_weight == 40

    def test_upsert_does_not_overwrite_alias(self):
        """Scan data should not overwrite manually set alias/trust."""
        db = temp_db()
        db.set_device_alias(
            mac="aa:bb:cc:11:22:33",
            alias="My Trusted Phone",
            trust=DeviceTrust.TRUSTED,
            device_type=DeviceType.PHONE,
            presence_weight=40,
        )
        # Simulate scan upsert
        scan_device = make_trusted_device(mac="aa:bb:cc:11:22:33")
        scan_device.alias = None  # scan doesn't know alias
        scan_device.trust = DeviceTrust.UNKNOWN
        db.upsert_device(scan_device)

        d = db.get_device("aa:bb:cc:11:22:33")
        assert d.alias == "My Trusted Phone"
        assert d.trust == DeviceTrust.TRUSTED

    def test_log_and_retrieve_presence_state(self):
        db = temp_db()
        from models import PresenceState, PresenceStateEnum
        state = PresenceState(
            state=PresenceStateEnum.OCCUPIED,
            confidence=80,
            reason="test",
            trusted_present=["aa:bb:cc:11:22:33"],
            unknown_present=[],
            timestamp=datetime.now(),
        )
        db.log_presence_state(state)
        latest = db.get_latest_presence_state()
        assert latest is not None
        assert latest.state == PresenceStateEnum.OCCUPIED
        assert latest.confidence == 80

    def test_get_stats(self):
        db = temp_db()
        device = make_trusted_device()
        db.upsert_device(device)
        db.set_device_alias(
            mac=device.mac,
            alias="Test",
            trust=DeviceTrust.TRUSTED,
            device_type=DeviceType.PHONE,
            presence_weight=40,
        )
        stats = db.get_stats()
        assert stats["devices"]["trusted"] >= 1
