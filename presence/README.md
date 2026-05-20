# 🏠 Apartment Presence Detection & Wi-Fi Analytics

A privacy-preserving, local-first system that uses your ASUS router's telemetry
to detect apartment occupancy, track known devices, alert on unknown devices,
and visualize Wi-Fi signal coverage.

**No cameras. No microphones. No cloud. No packet inspection.**

---

## What It Does

| Feature | Method |
|---------|--------|
| Occupancy detection | Trusted device Wi-Fi association → confidence scoring |
| Arrival / departure alerts | MAC appears/disappears from `wl assoclist` |
| Unknown device alerts | Unregistered MAC on Wi-Fi → Telegram notification |
| Wi-Fi heatmap | Manual RSSI measurements → interpolated coverage map |
| Local-only storage | SQLite database, logs stay on your machine |
| Telegram notifications | Bot API (outbound only, your chat only) |
| macOS notifications | `osascript` — no external deps |

---

## Architecture

```
ASUS Router (ASUSWRT-Merlin @ 192.168.50.1)
    │  SSH every 90s (read-only commands)
    ▼
┌─────────────────────────────────────────────────────────────┐
│  Collector Layer                                             │
│    ssh_collector.py  ← primary (dnsmasq + ARP + wl)        │
│    api_collector.py  ← HTTP fallback                        │
│    mock_collector.py ← offline testing                      │
└──────────────────────────┬──────────────────────────────────┘
                           │ ScanResult
┌──────────────────────────▼──────────────────────────────────┐
│  Detection Layer                                             │
│    device_registry.py  ← known/unknown classification       │
│    presence_engine.py  ← confidence 0–100 → OCCUPIED/EMPTY  │
└──────────────────────────┬──────────────────────────────────┘
                           │ PresenceState
┌──────────────────────────▼──────────────────────────────────┐
│  Alert Layer                                                 │
│    manager.py           ← diff detection, event generation  │
│    telegram_notifier.py ← Telegram Bot API                  │
│    macos_notifier.py    ← osascript notifications           │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────▼──────────────────────────────────┐
│  Storage Layer          SQLite (local only)                  │
│    devices              ← MAC registry + aliases            │
│    events               ← arrival/departure/alerts          │
│    presence_states      ← occupancy history                 │
│    rssi_measurements    ← heatmap data points               │
└─────────────────────────────────────────────────────────────┘
```

---

## Router Data Sources Used

All data collected via **read-only SSH commands** on the router itself.
No packet capture. No DNS snooping. No HTTP interception.

| Source | Command | Data extracted |
|--------|---------|----------------|
| DHCP leases | `cat /var/lib/misc/dnsmasq.leases` | MAC, IP, hostname |
| ARP table | `cat /proc/net/arp` | MAC, IP, reachability |
| Wi-Fi associations | `wl [iface] assoclist` | Active Wi-Fi clients |
| Per-client RSSI | `wl [iface] rssi <mac>` | Signal strength |
| Router uptime | `cat /proc/uptime` | Reboot detection |

---

## Quick Start

### 1. Prerequisites

```bash
# macOS: Install Homebrew if needed
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

# Python 3.11+
python3 --version

# Create and activate virtual environment
cd ~/presence
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

### 2. SSH Key Setup (Required)

```bash
# Generate a dedicated SSH key for the presence monitor
ssh-keygen -t ed25519 -C "presence-detector" -f ~/.ssh/id_ed25519_asus
# Do NOT set a passphrase (daemon needs unattended access)

# Add router to known hosts FIRST (security)
ssh-keyscan -H 192.168.50.1 >> ~/.ssh/known_hosts

# Copy public key to router
ssh-copy-id -i ~/.ssh/id_ed25519_asus.pub admin@192.168.50.1

# Test the connection
ssh -i ~/.ssh/id_ed25519_asus admin@192.168.50.1 "nvram get model"
```

> **On the router (ASUS Merlin):**
> Administration → System → Enable SSH Daemon → Port 22 → LAN only ✓

### 3. Configure

```bash
cp .env.example .env
```

Edit `.env` with your values:

```bash
# Required
ROUTER_HOST=192.168.50.1
ROUTER_SSH_KEY=~/.ssh/id_ed25519_asus
ROUTER_USER=admin

# Telegram (optional but recommended)
TELEGRAM_BOT_TOKEN=your_token_here
TELEGRAM_CHAT_ID=your_chat_id

# Tuning
OCCUPIED_THRESHOLD=65
EMPTY_THRESHOLD=30
```

### 4. Add Your Devices

Edit `config/known_devices.yaml` with your real MAC addresses:

```yaml
devices:
  - mac: "aa:bb:cc:dd:ee:ff"    # Your iPhone MAC
    alias: "My iPhone"
    device_type: "phone"
    presence_weight: 40
    trust: "trusted"
```

> **Find your MAC:**
> - iPhone: Settings → General → About → Wi-Fi Address
> - Mac: System Settings → Network → Wi-Fi → Details → Hardware Address
> - Apple Watch: Settings → General → About → Wi-Fi Address

### 5. Test Run

```bash
# Test without a router (demo mode)
python main.py --mock scan-now

# Test with real router
python main.py scan-now

# Test alerts
python main.py test-alerts
```

---

## CLI Reference

```
python main.py [OPTIONS] COMMAND

Options:
  --mock               Use mock/demo router data (no router needed)
  --scenario TEXT      Mock scenario: home|away|mixed|chaos
  -v, --verbose        Enable debug logging

Commands:
  scan-now            Run one scan and show results
  list-devices        Show all devices in the registry
  mark-known          Mark a device as trusted
  mark-unknown        Reset a device to unknown
  occupancy-status    Show current presence state
  history             Show presence or event history
  generate-heatmap    Generate Wi-Fi coverage heatmap PNG
  heatmap add         Add an RSSI measurement point
  heatmap list        List collected measurements
  heatmap demo        Load sample measurements (for testing)
  heatmap clear       Delete all measurements
  export-report       Export analytics JSON report
  daemon              Run continuous polling loop
  router-info         Query router metadata
  test-alerts         Send test notifications
  prune               Remove old data from database
```

### Examples

```bash
# Run a scan
python main.py scan-now

# See all devices, sorted by alias
python main.py list-devices --sort alias

# Register a device found in scan output
python main.py mark-known aa:bb:cc:dd:ee:ff \
  --alias "Bedroom TV" \
  --type tv \
  --weight 0

# Show last 48 hours of occupancy
python main.py history --hours 48

# Show recent events
python main.py history --events --limit 20

# Collect a heatmap measurement at position (3.5m, 2.0m)
python main.py heatmap add --x 3.5 --y 2.0 --label "bedroom"
# (auto-reads RSSI from macOS airport utility if --rssi not specified)

# Generate heatmap for 10x8m apartment, router at (2,6)
python main.py generate-heatmap \
  --width 10 --height 8 \
  --router-x 2.0 --router-y 6.5 \
  --output heatmap/output/coverage.png

# Start daemon (90s interval)
python main.py daemon --interval 90

# Demo: load sample data and generate heatmap immediately
python main.py --mock heatmap demo
python main.py generate-heatmap --width 10 --height 8
```

---

## Presence Confidence Scoring

The engine scores 0–100 for each scan:

| Condition | Effect |
|-----------|--------|
| Trusted phone on Wi-Fi | +40 pts (configurable) |
| Trusted laptop on Wi-Fi | +30 pts |
| Trusted watch on Wi-Fi | +20 pts |
| Device in ARP only (not Wi-Fi) | Weight × 0.5 |
| All trusted devices absent < 5 min | −0 pts (brief gap) |
| All trusted devices absent 5–15 min | −30 pts |
| All trusted devices absent 15–30 min | −50 pts |
| All trusted devices absent > 30 min | −70 pts |
| Router unreachable | → UNKNOWN (never EMPTY) |
| Router uptime < 3 min | → UNKNOWN (just rebooted) |
| OCCUPIED → EMPTY in one jump | → blocked → UNKNOWN |

**Final state:**
- Score ≥ 65 → **OCCUPIED** 🏠
- Score ≤ 30 → **EMPTY** 🌙
- Between → **UNKNOWN** ❓

---

## Wi-Fi Heatmap Guide

### Collecting Measurements

Walk to each position in your apartment. For each position:

```bash
# macOS: Read RSSI automatically
python main.py heatmap add --x 3.5 --y 2.0 --label "bedroom"

# Or read RSSI manually and enter it
# On iPhone: use "Network Analyzer" app → Wi-Fi → current AP → dBm value
python main.py heatmap add --x 3.5 --y 2.0 --rssi -68 --label "bedroom"

# macOS airport tool (if auto-detect fails):
/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport -I | grep agrCtlRSSI
```

**Recommended collection strategy:**
- Measure at room centers (living room, bedroom, kitchen, bathroom)
- Measure at corners
- Measure near walls
- 15–25 points gives a good interpolation
- More points near suspected dead zones

### Generate the Heatmap

```bash
# Measure your apartment dimensions (in meters)
python main.py generate-heatmap \
  --width 10 \
  --height 8 \
  --router-x 2.0 \
  --router-y 6.5 \
  --title "My Apartment Wi-Fi Coverage" \
  --output heatmap/output/coverage.png
```

### Coordinate System

```
(0,8) ──────────────────── (10,8)   ← far wall
  │                              │
  │    Living Room    Kitchen   │
  │                              │
  │    Hallway                  │
  │                              │
  │    Bedroom 1   Bedroom 2   │
  │                              │
(0,0) ──────────────────── (10,0)   ← entrance
```

> ⚠️ **Note:** This is an **approximate** visualization.
> RSSI measurements are sampled at specific locations and interpolated.
> This is NOT radar, NOT human tracking, NOT a precise RF simulation.
> Use it as a rough guide for router placement optimization.

---

## Telegram Setup

1. Open Telegram → search **@BotFather**
2. Send `/newbot` → follow prompts → copy the token
3. Send any message to your new bot
4. Get your chat ID:
   ```bash
   curl "https://api.telegram.org/bot{YOUR_TOKEN}/getUpdates"
   # Find: result[0].message.from.id
   ```
5. Add to `.env`:
   ```
   TELEGRAM_BOT_TOKEN=1234567890:ABCdef...
   TELEGRAM_CHAT_ID=987654321
   ```
6. Test: `python main.py test-alerts`

**Alert types you'll receive:**
- 🏠 Apartment is now OCCUPIED (occupancy changed)
- 🌙 Apartment is now EMPTY
- ℹ️ Alex's iPhone connected
- ⚠️ Unknown device joined network (MAC: xx:xx:xx:xx:xx:xx)
- ⚠️ Unknown device on network for 15 minutes

---

## macOS Auto-Start (launchd)

```bash
# Edit the plist — replace YOURUSER with your username
sed -i '' 's/YOURUSER/'"$USER"'/g' launchd/com.presence.scanner.plist

# Also update the Python path to your venv
# Default: /Users/YOURUSER/presence/.venv/bin/python
# Verify: ls ~/.venv/bin/python  or  which python3

# Install and start
cp launchd/com.presence.scanner.plist \
   ~/Library/LaunchAgents/

launchctl load ~/Library/LaunchAgents/com.presence.scanner.plist

# Verify
launchctl list | grep presence
tail -f logs/daemon.out.log
```

See `launchd/README.md` for full control commands and log rotation.

---

## Security Review

### What This System Does

- ✅ SSH read-only commands to router (no write operations)
- ✅ MAC addresses and IPs logged locally only
- ✅ Telegram notifications: outbound only, to your chat
- ✅ No packet capture, no DNS logging, no HTTP inspection
- ✅ No scanning outside your LAN
- ✅ SQLite database stored locally (`database/presence.db`)

### What This System Does NOT Do

- ❌ Wi-Fi cracking or key recovery
- ❌ Packet interception or MITM
- ❌ Deauthentication attacks
- ❌ Port scanning
- ❌ DNS query logging
- ❌ Browser history or traffic inspection
- ❌ Monitoring other people's networks

### Recommended Security Practices

**SSH Key:**
```bash
# Restrict key permissions
chmod 600 ~/.ssh/id_ed25519_asus
chmod 644 ~/.ssh/id_ed25519_asus.pub

# On the router: restrict SSH to LAN only
# Administration → System → SSH Daemon → LAN only
```

**Router SSH hardening (on router via SSH):**
```bash
# Restrict to your Mac's IP only (optional, via firewall rule)
# On Merlin: Administration → Firewall → Custom rules
```

**Database:**
```bash
# Restrict database permissions
chmod 600 database/presence.db
```

**Log files:**
```bash
chmod 600 logs/presence.log
```

**Never commit `.env`:**
```
# .gitignore already includes:
.env
database/*.db
logs/*.log
```

### Router Load Impact

| Operation | Frequency | CPU impact |
|-----------|-----------|-----------|
| SSH connect + 5 commands | Every 90s | Minimal (~0.5%) |
| `wl assoclist` × 3 radios | Every 90s | Negligible |
| `wl rssi` per client | Every 90s | ~1ms per device |
| `cat /proc/net/arp` | Every 90s | Negligible |

Total estimated router CPU overhead: **< 1%**

---

## SQLite Schema

```sql
-- Known/observed device registry
CREATE TABLE devices (
    mac             TEXT PRIMARY KEY,
    ip              TEXT,
    hostname        TEXT,
    vendor          TEXT,
    alias           TEXT,           -- your friendly name
    owner           TEXT,
    trust           TEXT DEFAULT 'unknown',
    device_type     TEXT DEFAULT 'unknown',
    presence_weight INTEGER DEFAULT 0,
    first_seen      TEXT,
    last_seen       TEXT,
    notes           TEXT
);

-- All detected events
CREATE TABLE events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type  TEXT,               -- device_appeared, occupancy_changed, etc.
    timestamp   TEXT,
    mac         TEXT,
    ip          TEXT,
    message     TEXT,
    severity    TEXT,               -- info, warning, critical
    data_json   TEXT                -- JSON payload
);

-- Occupancy state history
CREATE TABLE presence_states (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT,
    state           TEXT,           -- OCCUPIED, EMPTY, UNKNOWN
    confidence      INTEGER,        -- 0-100
    reason          TEXT,
    state_changed   INTEGER,        -- 0 or 1
    trusted_present TEXT,           -- JSON array of MACs
    unknown_present TEXT
);

-- Heatmap measurement points
CREATE TABLE rssi_measurements (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp   TEXT,
    x           REAL,               -- meters from origin
    y           REAL,
    rssi        REAL,               -- dBm
    label       TEXT,
    source_mac  TEXT
);

-- Scan diagnostics
CREATE TABLE scan_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp       TEXT,
    source          TEXT,           -- ssh, api, mock
    duration_ms     REAL,
    device_count    INTEGER,
    associated_count INTEGER,
    router_reachable INTEGER,
    error           TEXT
);
```

---

## Project Structure

```
presence/
├── main.py                     # CLI entry point
├── models.py                   # Shared dataclasses (Device, PresenceState, etc.)
├── requirements.txt
├── .env.example
├── config/
│   ├── config.yaml             # Main configuration
│   └── known_devices.yaml      # Your trusted device registry
├── database/
│   └── presence.db             # SQLite (auto-created)
├── logs/
│   └── presence.log            # Rotating log file
├── collector/
│   ├── base.py                 # Abstract base + parsing utilities
│   ├── ssh_collector.py        # ASUSWRT-Merlin SSH polling
│   ├── api_collector.py        # ASUS HTTP API fallback
│   └── mock_collector.py       # Test/demo mode
├── detection/
│   ├── device_registry.py      # Known device enrichment
│   └── presence_engine.py      # Confidence scoring + state machine
├── alerts/
│   ├── manager.py              # Event detection + dispatch
│   ├── telegram_notifier.py    # Telegram Bot API
│   └── macos_notifier.py       # osascript notifications
├── heatmap/
│   ├── generator.py            # RBF interpolation + matplotlib
│   ├── measurements.py         # RSSI collection helpers
│   └── output/                 # Generated PNG heatmaps
├── storage/
│   └── database.py             # SQLite wrapper
├── tests/
│   ├── fixtures.py
│   ├── test_collector.py
│   ├── test_detection.py
│   └── test_heatmap.py
└── launchd/
    ├── com.presence.scanner.plist
    └── README.md
```

---

## Running Tests

```bash
# From the presence/ directory with venv active
cd presence/
source .venv/bin/activate

# Run all tests
pytest tests/ -v

# With coverage report
pytest tests/ --cov=. --cov-report=term-missing

# Run specific test file
pytest tests/test_collector.py -v

# Run in offline mode (no network needed)
pytest tests/ -v --tb=short
```

---

## Troubleshooting

### SSH connection fails
```bash
# Check known_hosts entry exists
ssh-keyscan -H 192.168.50.1 >> ~/.ssh/known_hosts

# Test manually
ssh -i ~/.ssh/id_ed25519_asus -o StrictHostKeyChecking=yes admin@192.168.50.1 "uptime"

# Check key permissions
ls -la ~/.ssh/id_ed25519_asus
# Must be: -rw------- (600)
```

### Presence stuck at UNKNOWN
- Check trusted devices are in `known_devices.yaml` with correct MACs
- Verify `presence_weight > 0` for phone/laptop/watch
- Run `scan-now` and check if devices appear as `trusted` in output

### Heatmap generation fails: "ImportError"
```bash
pip install matplotlib numpy scipy
```

### Telegram alerts not sending
```bash
# Test the token
curl "https://api.telegram.org/bot{TOKEN}/getMe"

# Check chat ID is correct
curl "https://api.telegram.org/bot{TOKEN}/getUpdates"

python main.py test-alerts
```

### Router `wl` command not found
Some ASUS models use `iwconfig` instead. The SSH collector tries multiple
interfaces automatically. If all fail, use the API collector as fallback.

### High CPU on router
Increase polling interval:
```bash
# In .env:
# (run daemon with longer interval)
python main.py daemon --interval 120
```

---

## Operational Notes

- **Privacy:** All data is local. The only outbound connection is to
  Telegram's API when alerts fire (HTTPS, your bot token, your chat only).

- **Reliability:** Network outages do NOT flip the state to EMPTY.
  The engine holds state until trusted devices are confirmed absent.

- **Apple devices:** iPhones use randomized MAC addresses on iOS 14+
  for **new** networks. Your home Wi-Fi MAC (assigned when you first joined)
  is stable and will not change. The randomized MAC is only used
  during network discovery before joining.

- **Guests:** Unknown devices are alerted but not blocked. You can
  `mark-known` a guest's device temporarily, then `mark-unknown` when
  they leave.

---

## License

MIT — personal use, home networks only. Not for commercial surveillance.
