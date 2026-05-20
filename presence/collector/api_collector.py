"""
ASUS router HTTP API collector (fallback when SSH is unavailable).

Uses the undocumented-but-consistent ASUS/Merlin web API:
  POST /login.cgi          — authenticate, get asus_token cookie
  GET  /appGet.cgi         — fetch client list, uptime, etc.

This collector is the FALLBACK. Prefer SSH when available.
Credentials are loaded from .env — never hard-coded.

Security note:
  - Only communicates with the local router (192.168.50.x LAN).
  - Does not forward credentials anywhere.
  - Uses HTTP on LAN only (the router's built-in web interface).
"""

from __future__ import annotations

import base64
import hashlib
import logging
import time
from datetime import datetime
from typing import Dict, List, Optional

import requests
from requests.exceptions import RequestException

from collector.base import BaseCollector
from models import Device, ScanResult

logger = logging.getLogger(__name__)

# How long a session token is considered valid (seconds)
_TOKEN_TTL = 600


class APICollector(BaseCollector):
    """
    Polls the router via its local HTTPS/HTTP management API.

    ASUS uses a cookie-based auth. Login returns 'asus_token' cookie.
    """

    def __init__(
        self,
        host: str = "192.168.50.1",
        username: str = "admin",
        password: str = "",
        use_https: bool = False,
        port: Optional[int] = None,
        timeout: int = 10,
        oui_db: Optional[Dict[str, str]] = None,
    ):
        self.host = host
        self.username = username
        self.password = password
        scheme = "https" if use_https else "http"
        _port = port or (443 if use_https else 80)
        self.base_url = f"{scheme}://{host}:{_port}"
        self.timeout = timeout
        self.oui_db = oui_db or {}
        self._session = requests.Session()
        self._session.verify = False  # LAN-only; self-signed certs are common
        self._token_expiry: float = 0.0

    # ── Authentication ────────────────────────────────────────────────────────

    def _login(self) -> bool:
        """Authenticate and store session cookie. Returns True on success."""
        try:
            # ASUS uses base64(username:MD5(password)) in some firmware versions;
            # simpler versions use plain username/password POST params.
            login_payload = {
                "login_authorization": base64.b64encode(
                    f"{self.username}:{self.password}".encode()
                ).decode()
            }
            resp = self._session.post(
                f"{self.base_url}/login.cgi",
                data=login_payload,
                timeout=self.timeout,
                allow_redirects=False,
            )
            if resp.status_code in (200, 302):
                if "asus_token" in self._session.cookies or "asus_token" in resp.cookies:
                    self._token_expiry = time.monotonic() + _TOKEN_TTL
                    logger.debug("Router API login successful")
                    return True

            # Try alternative login path used by some Merlin builds
            resp2 = self._session.post(
                f"{self.base_url}/login.asp",
                data={"http_username": self.username, "http_passwd": self.password},
                timeout=self.timeout,
            )
            if resp2.status_code == 200:
                self._token_expiry = time.monotonic() + _TOKEN_TTL
                return True

        except RequestException as exc:
            logger.warning(f"API login failed: {exc}")
        return False

    def _ensure_authenticated(self) -> bool:
        if time.monotonic() < self._token_expiry:
            return True
        return self._login()

    # ── Data fetching ─────────────────────────────────────────────────────────

    def _get_client_list(self) -> List[Dict]:
        """Fetch client list from appGet.cgi."""
        if not self._ensure_authenticated():
            return []

        try:
            resp = self._session.get(
                f"{self.base_url}/appGet.cgi",
                params={"hook": "get_clientlist()"},
                timeout=self.timeout,
            )
            if resp.status_code != 200:
                return []

            data = resp.json()
            raw_clients = data.get("get_clientlist", {})
            if isinstance(raw_clients, dict):
                # Format: {"macaddr": {...client info...}, ...}
                return list(raw_clients.values())
            return []
        except Exception as exc:
            logger.warning(f"API client list fetch failed: {exc}")
            return []

    def _get_uptime(self) -> Optional[int]:
        try:
            resp = self._session.get(
                f"{self.base_url}/appGet.cgi",
                params={"hook": "get_uptime()"},
                timeout=self.timeout,
            )
            data = resp.json()
            uptime_str = data.get("get_uptime", "")
            # Format: "0 days, 2:14:05" or seconds
            import re
            m = re.search(r'(\d+)\s*days?,\s*(\d+):(\d+):(\d+)', uptime_str)
            if m:
                d, h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
                return d * 86400 + h * 3600 + mi * 60 + s
        except Exception:
            pass
        return None

    # ── BaseCollector interface ───────────────────────────────────────────────

    def is_available(self) -> bool:
        try:
            resp = self._session.get(
                f"{self.base_url}/", timeout=5
            )
            return resp.status_code in (200, 302, 401)
        except RequestException:
            return False

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass

    def collect(self) -> ScanResult:
        start = time.monotonic()
        now = datetime.now()
        devices: Dict[str, Device] = {}

        raw_clients = self._get_client_list()
        uptime_sec = self._get_uptime()

        if not raw_clients and not self._ensure_authenticated():
            duration = (time.monotonic() - start) * 1000
            return ScanResult(
                timestamp=now,
                devices=[],
                scan_duration_ms=duration,
                router_reachable=False,
                source="api",
                error="API authentication failed",
            )

        for client in raw_clients:
            mac = client.get("mac", "").lower()
            if not mac or len(mac) != 17:
                continue

            d = Device(mac=mac)
            d.ip = client.get("ip") or None
            d.hostname = client.get("name") or client.get("nickName") or None
            d.is_associated = client.get("isOnline", "0") == "1"
            d.last_seen = now
            d.first_seen = now

            if "api" not in d.sources:
                d.sources.append("api")

            if d.is_associated:
                d.sources.append("wifi")

            # Vendor from API response (if provided)
            if not d.vendor and self.oui_db:
                oui = mac.replace(":", "").upper()[:6]
                d.vendor = self.oui_db.get(oui)

            devices[mac] = d

        duration = (time.monotonic() - start) * 1000
        logger.info(
            f"API scan complete: {len(devices)} devices in {duration:.0f}ms"
        )

        return ScanResult(
            timestamp=now,
            devices=list(devices.values()),
            scan_duration_ms=duration,
            router_reachable=True,
            source="api",
            router_uptime_seconds=uptime_sec,
        )
