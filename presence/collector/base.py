"""
Abstract base class for all router collectors.
Concrete implementations: SSHCollector, APICollector, MockCollector.
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from typing import Optional

from models import ScanResult

logger = logging.getLogger(__name__)


class BaseCollector(ABC):
    """Contract for all collector backends."""

    @abstractmethod
    def collect(self) -> ScanResult:
        """Poll the router and return a ScanResult. Must not raise on transient errors
        — return ScanResult(router_reachable=False, error=...) instead."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this collector can reach the router."""

    @abstractmethod
    def close(self) -> None:
        """Release any persistent connections."""

    # ── Shared parsing utilities ──────────────────────────────────────────────

    @staticmethod
    def parse_dhcp_leases(raw: str) -> list:
        """
        Parse dnsmasq lease file.
        Format: <expiry_ts> <mac> <ip> <hostname> <client-id>
        Example:
          1748729456 aa:bb:cc:dd:ee:ff 192.168.50.100 my-iphone 01:aa:bb:cc:dd:ee:ff
        """
        entries = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 4:
                continue
            try:
                _, mac, ip, hostname = parts[0], parts[1], parts[2], parts[3]
                entries.append({
                    "mac": mac.lower(),
                    "ip": ip,
                    "hostname": None if hostname == '*' else hostname,
                    "source": "dhcp",
                })
            except Exception:
                continue
        return entries

    @staticmethod
    def parse_proc_net_arp(raw: str) -> list:
        """
        Parse /proc/net/arp kernel ARP table.
        Format:
          IP address       HW type     Flags       HW address            Mask     Device
          192.168.50.100   0x1         0x2         aa:bb:cc:dd:ee:ff     *        br0
        Flags 0x2 = complete entry (reachable).
        """
        entries = []
        for line in raw.splitlines()[1:]:  # skip header
            parts = line.split()
            if len(parts) < 4:
                continue
            ip, _, flags, mac = parts[0], parts[1], parts[2], parts[3]
            if mac == '00:00:00:00:00:00':
                continue
            if flags not in ('0x2', '0x6'):   # complete or permanent
                continue
            entries.append({
                "mac": mac.lower(),
                "ip": ip,
                "source": "arp",
            })
        return entries

    @staticmethod
    def parse_arp_a(raw: str) -> list:
        """
        Parse 'arp -a' output.
        Format: ? (192.168.50.1) at aa:bb:cc:dd:ee:ff [ether] on br0
        """
        entries = []
        pattern = re.compile(
            r'\((?P<ip>\d+\.\d+\.\d+\.\d+)\)\s+at\s+(?P<mac>[0-9a-fA-F:]{17})'
        )
        for line in raw.splitlines():
            m = pattern.search(line)
            if m:
                mac = m.group('mac').lower()
                if mac == '00:00:00:00:00:00':
                    continue
                entries.append({
                    "mac": mac,
                    "ip": m.group('ip'),
                    "source": "arp",
                })
        return entries

    @staticmethod
    def parse_wl_assoclist(raw: str) -> list:
        """
        Parse 'wl assoclist' output.
        Format:
          assoclist aa:bb:cc:dd:ee:ff
          assoclist 11:22:33:44:55:66
        """
        macs = []
        for line in raw.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[0].lower() == 'assoclist':
                macs.append(parts[1].lower())
        return macs

    @staticmethod
    def parse_wl_rssi(raw: str) -> Optional[int]:
        """Parse 'wl rssi <mac>' output. Returns dBm int or None."""
        raw = raw.strip()
        try:
            val = int(raw)
            if -120 <= val <= 0:
                return val
        except ValueError:
            pass
        return None

    @staticmethod
    def parse_uptime_seconds(raw: str) -> Optional[int]:
        """
        Parse Linux uptime output to extract system uptime in seconds.
        'uptime -s' gives: 2024-01-01 12:00:00
        'cat /proc/uptime' gives: 12345.67 9876.54
        """
        raw = raw.strip()
        # /proc/uptime format
        m = re.match(r'^(\d+\.\d+)', raw)
        if m:
            return int(float(m.group(1)))
        return None
