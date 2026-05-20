"""
macOS notification notifier.

Uses osascript (AppleScript) to send local macOS notifications.
Falls back to printing to stdout when not on macOS.
No external dependencies required.
"""

from __future__ import annotations

import logging
import os
import platform
import subprocess
from typing import Optional

from models import AlertEvent, AlertSeverity

logger = logging.getLogger(__name__)

_IS_MACOS = platform.system() == "Darwin"


class MacOSNotifier:
    """
    Sends notifications via macOS Notification Center.
    Requires macOS — silently no-ops on other platforms.
    """

    def __init__(
        self,
        app_name: str = "Presence Monitor",
        min_severity: AlertSeverity = AlertSeverity.WARNING,
        sound: bool = True,
    ):
        self.app_name = app_name
        self.min_severity = min_severity
        self.sound = sound

    def send_alert(self, event: AlertEvent) -> bool:
        severity_order = [AlertSeverity.INFO, AlertSeverity.WARNING, AlertSeverity.CRITICAL]
        if severity_order.index(event.severity) < severity_order.index(self.min_severity):
            return False

        icons = {
            AlertSeverity.INFO: "ℹ️",
            AlertSeverity.WARNING: "⚠️",
            AlertSeverity.CRITICAL: "🚨",
        }
        title = f"{icons[event.severity]} {event.event_type.value.replace('_', ' ').title()}"
        body = event.message[:200]

        return self._notify(title=title, body=body)

    def _notify(self, title: str, body: str, subtitle: Optional[str] = None) -> bool:
        if not _IS_MACOS:
            logger.debug(f"[macOS notif would show] {title}: {body}")
            return False

        sound_clause = 'sound name "Ping"' if self.sound else ""
        subtitle_clause = f'subtitle "{subtitle}"' if subtitle else ""
        script = (
            f'display notification "{_escape(body)}" '
            f'with title "{_escape(title)}" '
            f"{subtitle_clause} {sound_clause}"
        )

        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                logger.debug(f"macOS notification sent: {title}")
                return True
            logger.warning(f"osascript failed: {result.stderr}")
            return False
        except Exception as exc:
            logger.warning(f"macOS notification failed: {exc}")
            return False

    def test_connection(self) -> bool:
        return self._notify(
            title="✅ Presence Monitor",
            body="macOS notifications are working correctly.",
        )


def _escape(s: str) -> str:
    """Escape special chars for AppleScript string literals."""
    return s.replace("\\", "\\\\").replace('"', '\\"')
