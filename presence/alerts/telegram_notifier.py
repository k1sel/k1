"""
Telegram alert notifier.

Sends alerts via the Telegram Bot API (HTTPS, outbound only).
Configuration: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env

Setup:
  1. Talk to @BotFather on Telegram → create bot → get token
  2. Send any message to your bot
  3. GET https://api.telegram.org/bot{TOKEN}/getUpdates → find your chat_id
  4. Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env

Security: token never logged; chat_id is your private user/group ID.
Messages are sent to YOUR chat only — no public channels unless you configure one.
"""

from __future__ import annotations

import logging
import time
from typing import Optional

import requests
from requests.exceptions import RequestException

from models import AlertEvent, AlertSeverity

logger = logging.getLogger(__name__)

# Telegram rate limit: 30 messages/second to same chat.
# We add a small delay between sends to be safe.
_SEND_DELAY = 0.3

# Message parse mode
_PARSE_MODE = "Markdown"


class TelegramNotifier:
    """
    Sends formatted alert messages via Telegram Bot API.
    All messages go to the configured chat only.
    """

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        timeout: int = 10,
        min_severity: AlertSeverity = AlertSeverity.INFO,
        rate_limit_seconds: int = 60,
    ):
        """
        Args:
            bot_token: Telegram bot token from @BotFather
            chat_id: Your Telegram chat/user ID
            timeout: HTTP request timeout
            min_severity: Minimum severity level to send
            rate_limit_seconds: Minimum seconds between identical alert types
        """
        if not bot_token or not chat_id:
            raise ValueError(
                "TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set in .env"
            )
        self.bot_token = bot_token
        self.chat_id = str(chat_id)
        self.timeout = timeout
        self.min_severity = min_severity
        self.rate_limit_seconds = rate_limit_seconds
        self._api_base = f"https://api.telegram.org/bot{bot_token}"
        self._last_sent: dict = {}  # event_type → timestamp

    def send_alert(self, event: AlertEvent) -> bool:
        """
        Send an alert. Returns True on success.
        Rate-limits to avoid flooding — won't send the same event_type
        more than once per rate_limit_seconds.
        """
        # Severity filter
        severity_order = [AlertSeverity.INFO, AlertSeverity.WARNING, AlertSeverity.CRITICAL]
        if severity_order.index(event.severity) < severity_order.index(self.min_severity):
            logger.debug(f"Skipping {event.event_type.value} (below min severity)")
            return False

        # Rate limiting per event type
        now = time.monotonic()
        last = self._last_sent.get(event.event_type.value, 0)
        if now - last < self.rate_limit_seconds:
            logger.debug(
                f"Rate-limited {event.event_type.value} "
                f"({self.rate_limit_seconds - (now - last):.0f}s remaining)"
            )
            return False

        text = self._format_message(event)
        success = self._send_message(text)

        if success:
            self._last_sent[event.event_type.value] = now
            time.sleep(_SEND_DELAY)

        return success

    def send_message(self, text: str) -> bool:
        """Send a plain text message (for test/status commands)."""
        return self._send_message(text)

    def _format_message(self, event: AlertEvent) -> str:
        icons = {
            AlertSeverity.INFO: "ℹ️",
            AlertSeverity.WARNING: "⚠️",
            AlertSeverity.CRITICAL: "🚨",
        }
        icon = icons[event.severity]
        ts = event.timestamp.strftime("%H:%M:%S")
        title = event.event_type.value.replace("_", " ").title()

        lines = [
            f"{icon} *{title}*",
            event.message,
        ]

        # Add structured extra data if present
        data = event.data
        if data.get("device_name"):
            lines.append(f"📱 Device: `{data['device_name']}`")
        if data.get("mac"):
            lines.append(f"🔑 MAC: `{data['mac']}`")
        if data.get("ip"):
            lines.append(f"🌐 IP: `{data['ip']}`")
        if data.get("rssi"):
            lines.append(f"📶 Signal: {data['rssi']} dBm")
        if data.get("minutes_online"):
            lines.append(f"⏱ Online: {data['minutes_online']}m")
        if data.get("confidence"):
            lines.append(f"📊 Confidence: {data['confidence']}%")

        lines.append(f"\n_🏠 Presence Monitor · {ts}_")
        return "\n".join(lines)

    def _send_message(self, text: str) -> bool:
        try:
            resp = requests.post(
                f"{self._api_base}/sendMessage",
                json={
                    "chat_id": self.chat_id,
                    "text": text,
                    "parse_mode": _PARSE_MODE,
                    "disable_web_page_preview": True,
                },
                timeout=self.timeout,
            )
            if resp.status_code == 200:
                logger.info("Telegram message sent")
                return True
            else:
                logger.warning(
                    f"Telegram send failed: {resp.status_code} {resp.text[:200]}"
                )
                return False
        except RequestException as exc:
            logger.warning(f"Telegram request failed: {exc}")
            return False

    def test_connection(self) -> bool:
        """Send a test message. Returns True if successful."""
        try:
            resp = requests.get(
                f"{self._api_base}/getMe",
                timeout=self.timeout,
            )
            if resp.status_code == 200:
                data = resp.json()
                bot_name = data.get("result", {}).get("username", "unknown")
                logger.info(f"Telegram bot connected: @{bot_name}")
                return self._send_message(
                    f"✅ *Presence Monitor*\nBot connected: @{bot_name}\n"
                    f"_This is your test notification._"
                )
            return False
        except RequestException as exc:
            logger.warning(f"Telegram connection test failed: {exc}")
            return False
