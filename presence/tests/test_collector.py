"""
Tests for collector parsers and mock collector.
"""

import sys
from pathlib import Path

# Ensure project root is on sys.path
sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from collector.base import BaseCollector
from collector.mock_collector import MockCollector
from models import DeviceTrust


class TestParsers:
    """Unit tests for BaseCollector parsing utilities."""

    def test_parse_dhcp_leases_standard(self):
        raw = "1748729456 aa:bb:cc:dd:ee:ff 192.168.50.100 my-iphone 01:aa:bb:cc:dd:ee:ff"
        entries = BaseCollector.parse_dhcp_leases(raw)
        assert len(entries) == 1
        assert entries[0]["mac"] == "aa:bb:cc:dd:ee:ff"
        assert entries[0]["ip"] == "192.168.50.100"
        assert entries[0]["hostname"] == "my-iphone"
        assert entries[0]["source"] == "dhcp"

    def test_parse_dhcp_leases_wildcard_hostname(self):
        raw = "1748729456 aa:bb:cc:11:22:33 192.168.50.101 * 01:aa:bb:cc:11:22:33"
        entries = BaseCollector.parse_dhcp_leases(raw)
        assert entries[0]["hostname"] is None

    def test_parse_dhcp_leases_multiple(self):
        raw = (
            "1748729456 aa:bb:cc:11:22:33 192.168.50.100 iphone *\n"
            "1748729457 aa:bb:cc:44:55:66 192.168.50.101 macbook *\n"
            "\n"  # empty line should be skipped
            "1748729458 aa:bb:cc:77:88:99 192.168.50.102 watch *\n"
        )
        entries = BaseCollector.parse_dhcp_leases(raw)
        assert len(entries) == 3

    def test_parse_proc_net_arp(self):
        raw = (
            "IP address       HW type     Flags       HW address            Mask     Device\n"
            "192.168.50.1     0x1         0x2         aa:bb:cc:dd:ee:ff     *        br0\n"
            "192.168.50.100   0x1         0x2         11:22:33:44:55:66     *        br0\n"
            "192.168.50.200   0x1         0x0         00:00:00:00:00:00     *        br0\n"  # incomplete
        )
        entries = BaseCollector.parse_proc_net_arp(raw)
        assert len(entries) == 2
        assert entries[0]["mac"] == "aa:bb:cc:dd:ee:ff"
        assert entries[0]["ip"] == "192.168.50.1"

    def test_parse_proc_net_arp_skips_null_mac(self):
        raw = (
            "IP address       HW type     Flags       HW address            Mask     Device\n"
            "192.168.50.200   0x1         0x2         00:00:00:00:00:00     *        br0\n"
        )
        entries = BaseCollector.parse_proc_net_arp(raw)
        assert len(entries) == 0

    def test_parse_arp_a(self):
        raw = (
            "? (192.168.50.1) at aa:bb:cc:dd:ee:ff [ether] on br0\n"
            "? (192.168.50.100) at 11:22:33:44:55:66 [ether] on br0\n"
        )
        entries = BaseCollector.parse_arp_a(raw)
        assert len(entries) == 2
        assert entries[0]["ip"] == "192.168.50.1"
        assert entries[1]["mac"] == "11:22:33:44:55:66"

    def test_parse_wl_assoclist(self):
        raw = (
            "assoclist aa:bb:cc:11:22:33\n"
            "assoclist aa:bb:cc:44:55:66\n"
        )
        macs = BaseCollector.parse_wl_assoclist(raw)
        assert len(macs) == 2
        assert "aa:bb:cc:11:22:33" in macs
        assert "aa:bb:cc:44:55:66" in macs

    def test_parse_wl_assoclist_empty(self):
        macs = BaseCollector.parse_wl_assoclist("")
        assert macs == []

    def test_parse_wl_rssi_valid(self):
        assert BaseCollector.parse_wl_rssi("-65") == -65
        assert BaseCollector.parse_wl_rssi("-55\n") == -55
        assert BaseCollector.parse_wl_rssi("0") == 0

    def test_parse_wl_rssi_invalid(self):
        assert BaseCollector.parse_wl_rssi("") is None
        assert BaseCollector.parse_wl_rssi("error") is None
        assert BaseCollector.parse_wl_rssi("50") is None   # positive RSSI invalid

    def test_parse_uptime_seconds(self):
        assert BaseCollector.parse_uptime_seconds("12345.67 9876.54") == 12345
        assert BaseCollector.parse_uptime_seconds("3600.00 1800.00") == 3600


class TestMockCollector:
    """Tests for MockCollector in various scenarios."""

    def test_home_scenario(self):
        collector = MockCollector(scenario="home")
        result = collector.collect()
        assert result.router_reachable is True
        assert result.source == "mock"
        assert len(result.devices) > 0
        trusted = [d for d in result.devices if d.trust == DeviceTrust.TRUSTED]
        assert len(trusted) > 0

    def test_away_scenario(self):
        collector = MockCollector(scenario="away")
        result = collector.collect()
        # No trusted PERSONAL devices (weight > 0) on Wi-Fi in away scenario.
        # Infrastructure devices (TV, Roku) are trusted but weight=0 and always present.
        trusted_personal_wifi = [
            d for d in result.devices
            if d.trust == DeviceTrust.TRUSTED and d.is_associated and d.presence_weight > 0
        ]
        assert len(trusted_personal_wifi) == 0

    def test_mixed_scenario(self):
        collector = MockCollector(scenario="mixed")
        result = collector.collect()
        # Should have at least some trusted devices
        assert len(result.devices) > 0

    def test_scan_duration_reasonable(self):
        collector = MockCollector(scenario="home")
        result = collector.collect()
        # Mock scan should complete quickly (< 1 second)
        assert result.scan_duration_ms < 1000

    def test_rssi_in_valid_range(self):
        collector = MockCollector(scenario="home")
        result = collector.collect()
        for device in result.devices:
            if device.rssi is not None:
                assert -120 <= device.rssi <= -20, f"RSSI {device.rssi} out of range"

    def test_is_available(self):
        assert MockCollector().is_available() is True

    def test_close_no_error(self):
        collector = MockCollector()
        collector.close()  # should not raise
