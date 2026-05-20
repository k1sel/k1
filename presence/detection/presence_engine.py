"""
Presence Engine: converts enriched scan results into occupancy state.

State machine:
  OCCUPIED  — confidence ≥ OCCUPIED_THRESHOLD (default 65)
  EMPTY     — confidence ≤ EMPTY_THRESHOLD   (default 30)
  UNKNOWN   — between thresholds, or router unreachable

Confidence scoring (0–100):
  + Trusted phone associated to Wi-Fi           → +40 pts (configurable)
  + Trusted laptop associated                   → +30 pts
  + Trusted watch associated                    → +20 pts
  + Additional trusted devices                  → weight from registry
  − All trusted devices absent 5–15 min         → −30 pts
  − All trusted devices absent 15–30 min        → −50 pts
  − All trusted devices absent > 30 min         → −70 pts
  − Device only in ARP (not Wi-Fi associated)   → halved weight
  = Router unreachable                          → UNKNOWN (never flip to empty)
  = Router uptime < 3 min                       → UNKNOWN (just rebooted)

Key design principle:
  Router unreachable ≠ empty apartment.
  We never transition from OCCUPIED→EMPTY due to a network error.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple

from models import (
    Device,
    DeviceTrust,
    PresenceState,
    PresenceStateEnum,
    ScanResult,
)

logger = logging.getLogger(__name__)


class PresenceEngine:
    """
    Stateful presence evaluator. Maintains last-seen timestamps for trusted
    devices to calculate absence duration for confidence decay.
    """

    def __init__(
        self,
        occupied_threshold: int = 65,
        empty_threshold: int = 30,
        absence_decay_minutes: Tuple[int, int, int] = (5, 15, 30),
        absence_penalty: Tuple[int, int, int] = (30, 50, 70),
        arp_only_discount: float = 0.5,
        router_reboot_window_seconds: int = 180,
    ):
        self.occupied_threshold = occupied_threshold
        self.empty_threshold = empty_threshold
        self.absence_decay_minutes = absence_decay_minutes
        self.absence_penalty = absence_penalty
        self.arp_only_discount = arp_only_discount
        self.router_reboot_window = router_reboot_window_seconds

        # Track when each trusted device was last seen on Wi-Fi
        self._trusted_last_wifi: Dict[str, datetime] = {}
        self._previous_state: Optional[PresenceStateEnum] = None

    # ── Main evaluation ───────────────────────────────────────────────────────

    def evaluate(self, scan: ScanResult) -> PresenceState:
        """
        Given an enriched scan result, return a PresenceState with
        confidence score and occupancy determination.
        """
        now = scan.timestamp

        # ── Case 1: Router unreachable ────────────────────────────────────────
        if not scan.router_reachable:
            reason = "Router unreachable — state unknown, NOT marking as empty"
            logger.warning(reason)
            state = PresenceState(
                state=PresenceStateEnum.UNKNOWN,
                confidence=50,
                reason=reason,
                trusted_present=[],
                unknown_present=[],
                timestamp=now,
                previous_state=self._previous_state,
                state_changed=False,
            )
            return state

        # ── Case 2: Router just rebooted ──────────────────────────────────────
        if (
            scan.router_uptime_seconds is not None
            and scan.router_uptime_seconds < self.router_reboot_window
        ):
            reason = (
                f"Router uptime {scan.router_uptime_seconds}s — "
                "too soon after reboot to determine occupancy"
            )
            logger.info(reason)
            state = PresenceState(
                state=PresenceStateEnum.UNKNOWN,
                confidence=50,
                reason=reason,
                trusted_present=[],
                unknown_present=[],
                timestamp=now,
                previous_state=self._previous_state,
                state_changed=False,
            )
            return state

        # ── Gather trusted and unknown devices from scan ───────────────────────
        trusted_present: List[Device] = []
        unknown_present: List[Device] = []

        for device in scan.devices:
            if device.trust == DeviceTrust.TRUSTED:
                if device.is_associated or "wifi" in device.sources:
                    trusted_present.append(device)
                    self._trusted_last_wifi[device.mac] = now
                elif "arp" in device.sources or "dhcp" in device.sources:
                    # Trusted device in ARP but not on Wi-Fi — could be sleeping
                    # Update last-seen only if not already tracked
                    # Do NOT update _trusted_last_wifi (it wasn't on Wi-Fi)
                    pass
            else:
                if device.is_associated:
                    unknown_present.append(device)

        # ── Calculate confidence score ─────────────────────────────────────────
        score = 0
        reasons: List[str] = []

        if trusted_present:
            for device in trusted_present:
                weight = device.presence_weight
                if not device.is_associated:
                    weight = int(weight * self.arp_only_discount)
                score += weight
                reasons.append(
                    f"+{weight} {device.display_name}"
                    + ("" if device.is_associated else " (ARP-only)")
                )
            # Cap at 95 — never be 100% certain from Wi-Fi alone
            score = min(score, 95)
        else:
            # No trusted devices currently on Wi-Fi — apply absence decay
            score, absence_reason = self._apply_absence_decay(now)
            reasons.append(absence_reason)

        # ── Determine state ────────────────────────────────────────────────────
        if score >= self.occupied_threshold:
            new_state = PresenceStateEnum.OCCUPIED
        elif score <= self.empty_threshold:
            new_state = PresenceStateEnum.EMPTY
        else:
            new_state = PresenceStateEnum.UNKNOWN

        # Prevent OCCUPIED→EMPTY in a single jump when devices briefly disappear
        # (e.g., phone in airplane mode for 2 minutes)
        if (
            self._previous_state == PresenceStateEnum.OCCUPIED
            and new_state == PresenceStateEnum.EMPTY
            and score > 20
        ):
            new_state = PresenceStateEnum.UNKNOWN
            reasons.append("⚑ Guarding OCCUPIED→EMPTY transition")

        state_changed = new_state != self._previous_state and self._previous_state is not None
        self._previous_state = new_state

        reason_str = "; ".join(reasons) if reasons else "No trusted devices detected"
        logger.info(
            f"Presence: {new_state.value} (confidence={score}) — {reason_str}"
        )

        return PresenceState(
            state=new_state,
            confidence=score,
            reason=reason_str,
            trusted_present=[d.mac for d in trusted_present],
            unknown_present=[d.mac for d in unknown_present],
            timestamp=now,
            previous_state=self._previous_state,
            state_changed=state_changed,
        )

    # ── Absence decay ─────────────────────────────────────────────────────────

    def _apply_absence_decay(self, now: datetime) -> Tuple[int, str]:
        """
        Calculate confidence penalty based on how long trusted devices
        have been absent from Wi-Fi.

        Returns (confidence_score, reason_string).
        """
        if not self._trusted_last_wifi:
            return 10, "No trusted devices have ever been seen on this network"

        # Find the most recently seen trusted device
        most_recent = max(self._trusted_last_wifi.values())
        minutes_absent = (now - most_recent).total_seconds() / 60

        # Progressive penalty
        if minutes_absent < self.absence_decay_minutes[0]:
            score = 50
            reason = f"Trusted devices absent {minutes_absent:.0f}m (short gap)"
        elif minutes_absent < self.absence_decay_minutes[1]:
            score = 100 - self.absence_penalty[0]
            reason = f"Trusted devices absent {minutes_absent:.0f}m"
        elif minutes_absent < self.absence_decay_minutes[2]:
            score = 100 - self.absence_penalty[1]
            reason = f"Trusted devices absent {minutes_absent:.0f}m"
        else:
            score = 100 - self.absence_penalty[2]
            reason = f"Trusted devices absent {minutes_absent:.0f}m (likely empty)"

        return max(0, score), reason

    # ── State accessors ───────────────────────────────────────────────────────

    @property
    def previous_state(self) -> Optional[PresenceStateEnum]:
        return self._previous_state

    def reset(self) -> None:
        """Clear cached state (e.g., on startup from fresh DB)."""
        self._trusted_last_wifi.clear()
        self._previous_state = None

    def seed_from_db(self, last_presence: Optional[PresenceState]) -> None:
        """Initialize state from the last persisted presence record."""
        if last_presence:
            self._previous_state = last_presence.state
            logger.info(
                f"Seeded presence engine from DB: "
                f"last state = {last_presence.state.value} "
                f"at {last_presence.timestamp}"
            )
