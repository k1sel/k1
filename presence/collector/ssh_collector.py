"""
ASUSWRT-Merlin SSH collector.

Connects to the router via SSH (key-based preferred, password fallback)
and extracts client data from:
  1. /var/lib/misc/dnsmasq.leases      — DHCP leases (hostname + IP)
  2. /proc/net/arp                     — kernel ARP table
  3. wl [iface] assoclist              — Wi-Fi associations (2.4 + 5GHz)
  4. wl [iface] rssi <mac>             — per-client signal strength
  5. /proc/uptime                      — router uptime (router-reboot detection)

Design constraints:
  - Does NOT capture packet contents, DNS queries, or HTTP traffic.
  - Does NOT perform port scanning or ARP spoofing.
  - Uses ICMP or SSH only; no offensive probing.
  - Polling interval ≥ 60 s to avoid router CPU impact.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from typing import Dict, List, Optional

try:
    import paramiko
    PARAMIKO_AVAILABLE = True
except ImportError:
    PARAMIKO_AVAILABLE = False

from collector.base import BaseCollector
from models import Device, ScanResult

logger = logging.getLogger(__name__)

# Wi-Fi interface names commonly found on ASUS routers (Broadcom-based).
# The collector tries each until one succeeds.
_WL_INTERFACES = ["", "-i eth1", "-i eth2", "-i eth3", "-i eth6", "-i eth7"]


class SSHCollector(BaseCollector):
    """
    Polls an ASUSWRT-Merlin router via SSH.

    Configuration via environment / config.yaml:
      ROUTER_HOST      — 192.168.50.1
      ROUTER_SSH_PORT  — 22
      ROUTER_USER      — admin
      ROUTER_SSH_KEY   — ~/.ssh/id_ed25519_asus  (preferred)
      ROUTER_PASSWORD  — (fallback, stored in .env only)
    """

    def __init__(
        self,
        host: str,
        username: str = "admin",
        key_file: Optional[str] = None,
        password: Optional[str] = None,
        port: int = 22,
        connect_timeout: int = 10,
        command_timeout: int = 8,
        oui_db: Optional[Dict[str, str]] = None,
    ):
        if not PARAMIKO_AVAILABLE:
            raise ImportError(
                "paramiko is required for SSH collection. "
                "Install with: pip install paramiko"
            )
        self.host = host
        self.username = username
        self.key_file = key_file
        self.password = password
        self.port = port
        self.connect_timeout = connect_timeout
        self.command_timeout = command_timeout
        self.oui_db = oui_db or {}
        self._ssh: Optional[paramiko.SSHClient] = None

    # ── Connection management ─────────────────────────────────────────────────

    def _connect(self) -> None:
        """Establish SSH connection (or reuse existing)."""
        if self._ssh and self._ssh.get_transport() and self._ssh.get_transport().is_active():
            return  # already connected

        client = paramiko.SSHClient()
        # Only accept host keys that are already in known_hosts.
        # For first-time setup, the README instructs users to run:
        #   ssh-keyscan -H 192.168.50.1 >> ~/.ssh/known_hosts
        client.load_system_host_keys()
        client.set_missing_host_key_policy(paramiko.RejectPolicy())

        connect_kwargs: Dict = {
            "hostname": self.host,
            "port": self.port,
            "username": self.username,
            "timeout": self.connect_timeout,
            "banner_timeout": self.connect_timeout,
            "auth_timeout": self.connect_timeout,
            "allow_agent": False,
            "look_for_keys": False,
        }

        if self.key_file:
            connect_kwargs["key_filename"] = self.key_file
            connect_kwargs["password"] = None
        elif self.password:
            connect_kwargs["password"] = self.password
        else:
            raise ValueError(
                "Either ROUTER_SSH_KEY or ROUTER_PASSWORD must be set in .env"
            )

        client.connect(**connect_kwargs)
        self._ssh = client
        logger.debug(f"SSH connected to {self.host}:{self.port}")

    def _run(self, cmd: str) -> str:
        """Run a command, return stdout as string. Returns empty string on error."""
        try:
            self._connect()
            stdin, stdout, stderr = self._ssh.exec_command(
                cmd, timeout=self.command_timeout
            )
            output = stdout.read().decode("utf-8", errors="replace")
            err = stderr.read().decode("utf-8", errors="replace").strip()
            if err and not output:
                logger.debug(f"stderr for '{cmd}': {err}")
            return output
        except Exception as exc:
            logger.debug(f"Command '{cmd}' failed: {exc}")
            return ""

    def is_available(self) -> bool:
        try:
            self._connect()
            return True
        except Exception as exc:
            logger.warning(f"Router SSH not available: {exc}")
            return False

    def close(self) -> None:
        if self._ssh:
            try:
                self._ssh.close()
            except Exception:
                pass
            self._ssh = None

    # ── Collect ───────────────────────────────────────────────────────────────

    def collect(self) -> ScanResult:
        start = time.monotonic()
        now = datetime.now()
        devices: Dict[str, Device] = {}

        # ── 1. DHCP leases ────────────────────────────────────────────────────
        try:
            raw = self._run("cat /var/lib/misc/dnsmasq.leases 2>/dev/null")
            for entry in self.parse_dhcp_leases(raw):
                mac = entry["mac"]
                d = devices.setdefault(mac, Device(mac=mac))
                d.ip = entry["ip"]
                if entry["hostname"]:
                    d.hostname = entry["hostname"]
                if "dhcp" not in d.sources:
                    d.sources.append("dhcp")
        except Exception as exc:
            logger.warning(f"DHCP lease collection failed: {exc}")

        # ── 2. ARP table ──────────────────────────────────────────────────────
        try:
            raw = self._run("cat /proc/net/arp 2>/dev/null")
            entries = self.parse_proc_net_arp(raw) if raw.strip() else []
            if not entries:
                raw = self._run("arp -a 2>/dev/null")
                entries = self.parse_arp_a(raw)
            for entry in entries:
                mac = entry["mac"]
                d = devices.setdefault(mac, Device(mac=mac))
                if not d.ip:
                    d.ip = entry["ip"]
                if "arp" not in d.sources:
                    d.sources.append("arp")
        except Exception as exc:
            logger.warning(f"ARP collection failed: {exc}")

        # ── 3. Wi-Fi associations (multi-radio) ───────────────────────────────
        wifi_macs: set = set()
        for iface_flag in _WL_INTERFACES:
            cmd = f"wl {iface_flag} assoclist 2>/dev/null".replace("  ", " ").strip()
            raw = self._run(cmd)
            if "error" in raw.lower() or "usage" in raw.lower():
                continue
            found = self.parse_wl_assoclist(raw)
            if found:
                wifi_macs.update(found)
                logger.debug(f"wl {iface_flag}: found {len(found)} clients")

        for mac in wifi_macs:
            d = devices.setdefault(mac, Device(mac=mac))
            d.is_associated = True
            if "wifi" not in d.sources:
                d.sources.append("wifi")

        # ── 4. Per-client RSSI (only for Wi-Fi-associated devices) ────────────
        for mac in wifi_macs:
            rssi = None
            for iface_flag in _WL_INTERFACES:
                cmd = f"wl {iface_flag} rssi {mac} 2>/dev/null".replace("  ", " ").strip()
                raw = self._run(cmd).strip()
                rssi = self.parse_wl_rssi(raw)
                if rssi is not None:
                    break
            if rssi is not None:
                devices[mac].rssi = rssi

        # ── 5. Router uptime (for reboot detection) ───────────────────────────
        uptime_sec = None
        raw = self._run("cat /proc/uptime 2>/dev/null").strip()
        if raw:
            uptime_sec = self.parse_uptime_seconds(raw)

        # ── 6. OUI vendor lookup ──────────────────────────────────────────────
        for d in devices.values():
            if not d.vendor and self.oui_db:
                d.vendor = self._lookup_vendor(d.mac)

        # ── 7. Timestamps ─────────────────────────────────────────────────────
        for d in devices.values():
            d.last_seen = now
            if d.first_seen is None:
                d.first_seen = now

        duration_ms = (time.monotonic() - start) * 1000
        logger.info(
            f"SSH scan complete: {len(devices)} devices "
            f"({len(wifi_macs)} on Wi-Fi) in {duration_ms:.0f}ms"
        )

        return ScanResult(
            timestamp=now,
            devices=list(devices.values()),
            scan_duration_ms=duration_ms,
            router_reachable=True,
            source="ssh",
            router_uptime_seconds=uptime_sec,
        )

    def _lookup_vendor(self, mac: str) -> Optional[str]:
        """Simple OUI prefix lookup from in-memory dict."""
        oui = mac.replace(":", "").upper()[:6]
        return self.oui_db.get(oui)

    # ── Router info helpers ───────────────────────────────────────────────────

    def get_router_info(self) -> Dict:
        """Fetch NVRAM-based router metadata."""
        info = {}
        for key in ["model", "firmver", "buildno", "lan_ipaddr", "wl0_ssid", "wl1_ssid"]:
            raw = self._run(f"nvram get {key} 2>/dev/null").strip()
            if raw:
                info[key] = raw
        # Also grab kernel version
        raw = self._run("uname -r 2>/dev/null").strip()
        if raw:
            info["kernel"] = raw
        return info
