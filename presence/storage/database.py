"""
SQLite storage layer.
All data stays local — no cloud writes, no external connections.

Schema:
  devices             — known/unknown device registry
  events              — arrival/departure/alert events
  presence_states     — historical occupancy states + confidence
  rssi_measurements   — heatmap data points
  scan_runs           — scan metadata / diagnostics
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Generator, List, Optional, Tuple

from models import (
    AlertEvent,
    Device,
    DeviceTrust,
    DeviceType,
    EventType,
    PresenceState,
    PresenceStateEnum,
    RSSIMeasurement,
    ScanResult,
)

logger = logging.getLogger(__name__)

# ─── Schema ──────────────────────────────────────────────────────────────────

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS devices (
    mac             TEXT PRIMARY KEY,
    ip              TEXT,
    hostname        TEXT,
    vendor          TEXT,
    alias           TEXT,
    owner           TEXT,
    trust           TEXT NOT NULL DEFAULT 'unknown',
    device_type     TEXT NOT NULL DEFAULT 'unknown',
    presence_weight INTEGER NOT NULL DEFAULT 0,
    first_seen      TEXT,
    last_seen       TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now')),
    notes           TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type      TEXT NOT NULL,
    timestamp       TEXT NOT NULL,
    mac             TEXT,
    ip              TEXT,
    message         TEXT,
    severity        TEXT NOT NULL DEFAULT 'info',
    data_json       TEXT,
    FOREIGN KEY (mac) REFERENCES devices(mac)
);

CREATE TABLE IF NOT EXISTS presence_states (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT NOT NULL,
    state           TEXT NOT NULL,
    confidence      INTEGER NOT NULL,
    reason          TEXT,
    state_changed   INTEGER NOT NULL DEFAULT 0,
    trusted_present TEXT,   -- JSON array of MACs
    unknown_present TEXT    -- JSON array of MACs
);

CREATE TABLE IF NOT EXISTS rssi_measurements (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   TEXT NOT NULL,
    x           REAL NOT NULL,
    y           REAL NOT NULL,
    rssi        REAL NOT NULL,
    label       TEXT,
    source_mac  TEXT,
    notes       TEXT
);

CREATE TABLE IF NOT EXISTS scan_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT NOT NULL,
    source          TEXT,
    duration_ms     REAL,
    device_count    INTEGER,
    associated_count INTEGER,
    router_reachable INTEGER,
    error           TEXT
);

-- Indices for common queries
CREATE INDEX IF NOT EXISTS idx_events_timestamp   ON events(timestamp);
CREATE INDEX IF NOT EXISTS idx_events_mac         ON events(mac);
CREATE INDEX IF NOT EXISTS idx_events_type        ON events(event_type);
CREATE INDEX IF NOT EXISTS idx_presence_timestamp ON presence_states(timestamp);
CREATE INDEX IF NOT EXISTS idx_rssi_timestamp     ON rssi_measurements(timestamp);
"""


# ─── Database class ──────────────────────────────────────────────────────────

class Database:
    """Thread-safe SQLite wrapper for presence detection data."""

    def __init__(self, db_path: str = "database/presence.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _conn(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(
            str(self.db_path),
            detect_types=sqlite3.PARSE_DECLTYPES,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(SCHEMA_SQL)
        logger.debug(f"Database initialized at {self.db_path}")

    # ── Device Registry ──────────────────────────────────────────────────────

    def upsert_device(self, device: Device) -> None:
        """Insert or update a device record. Trust/alias are never overwritten from scan data."""
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO devices (mac, ip, hostname, vendor, first_seen, last_seen, updated_at)
                VALUES (:mac, :ip, :hostname, :vendor, :first_seen, :last_seen, datetime('now'))
                ON CONFLICT(mac) DO UPDATE SET
                    ip          = COALESCE(:ip, ip),
                    hostname    = COALESCE(:hostname, hostname),
                    vendor      = COALESCE(:vendor, vendor),
                    last_seen   = :last_seen,
                    updated_at  = datetime('now')
                """,
                {
                    "mac": device.mac,
                    "ip": device.ip,
                    "hostname": device.hostname,
                    "vendor": device.vendor,
                    "first_seen": (device.first_seen or device.last_seen or datetime.now()).isoformat(),
                    "last_seen": (device.last_seen or datetime.now()).isoformat(),
                },
            )

    def set_device_alias(
        self,
        mac: str,
        alias: str,
        owner: Optional[str] = None,
        trust: DeviceTrust = DeviceTrust.TRUSTED,
        device_type: DeviceType = DeviceType.UNKNOWN,
        presence_weight: int = 0,
        notes: Optional[str] = None,
    ) -> None:
        """Mark a device as known / trusted from the CLI or config loader."""
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO devices (mac, alias, owner, trust, device_type, presence_weight, notes, updated_at)
                VALUES (:mac, :alias, :owner, :trust, :device_type, :presence_weight, :notes, datetime('now'))
                ON CONFLICT(mac) DO UPDATE SET
                    alias           = :alias,
                    owner           = COALESCE(:owner, owner),
                    trust           = :trust,
                    device_type     = :device_type,
                    presence_weight = :presence_weight,
                    notes           = COALESCE(:notes, notes),
                    updated_at      = datetime('now')
                """,
                {
                    "mac": mac,
                    "alias": alias,
                    "owner": owner,
                    "trust": trust.value,
                    "device_type": device_type.value,
                    "presence_weight": presence_weight,
                    "notes": notes,
                },
            )

    def get_device(self, mac: str) -> Optional[Device]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM devices WHERE mac = ?", (mac,)
            ).fetchone()
        return self._row_to_device(row) if row else None

    def get_all_devices(self) -> List[Device]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM devices ORDER BY last_seen DESC"
            ).fetchall()
        return [self._row_to_device(r) for r in rows]

    def get_trusted_devices(self) -> List[Device]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM devices WHERE trust = 'trusted' ORDER BY alias"
            ).fetchall()
        return [self._row_to_device(r) for r in rows]

    def _row_to_device(self, row: sqlite3.Row) -> Device:
        d = Device(mac=row["mac"])
        d.ip = row["ip"]
        d.hostname = row["hostname"]
        d.vendor = row["vendor"]
        d.alias = row["alias"]
        d.owner = row["owner"]
        d.trust = DeviceTrust(row["trust"]) if row["trust"] else DeviceTrust.UNKNOWN
        d.device_type = DeviceType(row["device_type"]) if row["device_type"] else DeviceType.UNKNOWN
        d.presence_weight = row["presence_weight"] or 0
        if row["first_seen"]:
            d.first_seen = datetime.fromisoformat(row["first_seen"])
        if row["last_seen"]:
            d.last_seen = datetime.fromisoformat(row["last_seen"])
        return d

    # ── Events ────────────────────────────────────────────────────────────────

    def log_event(self, event: AlertEvent, mac: Optional[str] = None, ip: Optional[str] = None) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO events (event_type, timestamp, mac, ip, message, severity, data_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_type.value,
                    event.timestamp.isoformat(),
                    mac,
                    ip,
                    event.message,
                    event.severity.value,
                    json.dumps(event.data),
                ),
            )

    def get_events(
        self,
        limit: int = 50,
        event_type: Optional[str] = None,
        mac: Optional[str] = None,
        since: Optional[datetime] = None,
    ) -> List[Dict]:
        conditions = []
        params: List = []

        if event_type:
            conditions.append("event_type = ?")
            params.append(event_type)
        if mac:
            conditions.append("mac = ?")
            params.append(mac)
        if since:
            conditions.append("timestamp >= ?")
            params.append(since.isoformat())

        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        params.append(limit)

        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM events {where} ORDER BY timestamp DESC LIMIT ?",
                params,
            ).fetchall()

        return [dict(r) for r in rows]

    # ── Presence States ───────────────────────────────────────────────────────

    def log_presence_state(self, state: PresenceState) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO presence_states
                    (timestamp, state, confidence, reason, state_changed, trusted_present, unknown_present)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    state.timestamp.isoformat(),
                    state.state.value,
                    state.confidence,
                    state.reason,
                    1 if state.state_changed else 0,
                    json.dumps(state.trusted_present),
                    json.dumps(state.unknown_present),
                ),
            )

    def get_latest_presence_state(self) -> Optional[PresenceState]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM presence_states ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        return PresenceState(
            state=PresenceStateEnum(row["state"]),
            confidence=row["confidence"],
            reason=row["reason"] or "",
            trusted_present=json.loads(row["trusted_present"] or "[]"),
            unknown_present=json.loads(row["unknown_present"] or "[]"),
            timestamp=datetime.fromisoformat(row["timestamp"]),
        )

    def get_presence_history(self, hours: int = 24) -> List[Dict]:
        since = (datetime.now() - timedelta(hours=hours)).isoformat()
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM presence_states
                WHERE timestamp >= ?
                ORDER BY timestamp DESC
                """,
                (since,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ── Scan Runs ─────────────────────────────────────────────────────────────

    def log_scan(self, result: ScanResult) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO scan_runs
                    (timestamp, source, duration_ms, device_count, associated_count, router_reachable, error)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.timestamp.isoformat(),
                    result.source,
                    result.scan_duration_ms,
                    result.total_count,
                    result.associated_count,
                    1 if result.router_reachable else 0,
                    result.error,
                ),
            )

    # ── RSSI Measurements ─────────────────────────────────────────────────────

    def add_rssi_measurement(self, m: RSSIMeasurement) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO rssi_measurements (timestamp, x, y, rssi, label, source_mac, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    m.timestamp.isoformat(),
                    m.x, m.y, m.rssi,
                    m.label, m.source_mac, None,
                ),
            )

    def get_rssi_measurements(
        self, since: Optional[datetime] = None, source_mac: Optional[str] = None
    ) -> List[RSSIMeasurement]:
        conditions = []
        params: List = []
        if since:
            conditions.append("timestamp >= ?")
            params.append(since.isoformat())
        if source_mac:
            conditions.append("source_mac = ?")
            params.append(source_mac)

        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""

        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM rssi_measurements {where} ORDER BY timestamp DESC",
                params,
            ).fetchall()

        return [
            RSSIMeasurement(
                x=r["x"], y=r["y"], rssi=r["rssi"],
                timestamp=datetime.fromisoformat(r["timestamp"]),
                label=r["label"], source_mac=r["source_mac"],
            )
            for r in rows
        ]

    def clear_rssi_measurements(self) -> int:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM rssi_measurements")
        return cur.rowcount

    # ── Analytics ─────────────────────────────────────────────────────────────

    def get_stats(self) -> Dict:
        with self._conn() as conn:
            device_counts = dict(
                conn.execute(
                    "SELECT trust, COUNT(*) as n FROM devices GROUP BY trust"
                ).fetchall()
            )
            event_count = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            scan_count = conn.execute("SELECT COUNT(*) FROM scan_runs").fetchone()[0]
            rssi_count = conn.execute("SELECT COUNT(*) FROM rssi_measurements").fetchone()[0]
            latest_scan = conn.execute(
                "SELECT MAX(timestamp) FROM scan_runs"
            ).fetchone()[0]

        return {
            "devices": {
                "trusted": device_counts.get("trusted", 0),
                "unknown": device_counts.get("unknown", 0),
                "blocked": device_counts.get("blocked", 0),
                "total": sum(device_counts.values()),
            },
            "events_total": event_count,
            "scans_total": scan_count,
            "rssi_measurements": rssi_count,
            "latest_scan": latest_scan,
        }

    def prune_old_data(self, keep_days: int = 30) -> Tuple[int, int]:
        """Remove old events and scan runs. Returns (events_deleted, scans_deleted)."""
        cutoff = (datetime.now() - timedelta(days=keep_days)).isoformat()
        with self._conn() as conn:
            e = conn.execute(
                "DELETE FROM events WHERE timestamp < ?", (cutoff,)
            ).rowcount
            s = conn.execute(
                "DELETE FROM scan_runs WHERE timestamp < ?", (cutoff,)
            ).rowcount
            p = conn.execute(
                "DELETE FROM presence_states WHERE timestamp < ?", (cutoff,)
            ).rowcount
        return e + p, s
