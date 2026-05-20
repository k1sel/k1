# launchd Setup — macOS Auto-Start

This directory contains launchd plist files for running the presence
monitor as a background service on macOS.

## Service: com.presence.scanner

Runs the daemon on a fixed 90-second polling interval.

### Installation

1. **Edit the plist** — replace `YOURUSER` with your macOS username and
   adjust the Python path to your virtual environment:

```bash
# Find your username
whoami

# Find your venv Python
ls ~/presence/.venv/bin/python
# Or if using system Python:
which python3
```

2. **Copy to LaunchAgents**:
```bash
cp ~/presence/launchd/com.presence.scanner.plist \
   ~/Library/LaunchAgents/com.presence.scanner.plist
```

3. **Load the service**:
```bash
launchctl load ~/Library/LaunchAgents/com.presence.scanner.plist
```

4. **Verify it's running**:
```bash
launchctl list | grep presence
# Should show: PID   0   com.presence.scanner
```

5. **Check logs**:
```bash
tail -f ~/presence/logs/daemon.out.log
tail -f ~/presence/logs/daemon.err.log
```

### Control Commands

```bash
# Stop the daemon
launchctl unload ~/Library/LaunchAgents/com.presence.scanner.plist

# Start the daemon
launchctl load ~/Library/LaunchAgents/com.presence.scanner.plist

# Restart
launchctl kickstart -k gui/$(id -u)/com.presence.scanner

# Check status
launchctl print gui/$(id -u)/com.presence.scanner
```

### Disable Auto-Start on Login

```bash
# Unload without removing — won't restart on next login
launchctl unload ~/Library/LaunchAgents/com.presence.scanner.plist

# Permanently remove
launchctl unload ~/Library/LaunchAgents/com.presence.scanner.plist
rm ~/Library/LaunchAgents/com.presence.scanner.plist
```

## Log Rotation

macOS doesn't auto-rotate these logs. Use `newsyslog` or a cron job:

```bash
# Add to crontab (crontab -e):
# Rotate logs weekly, keep 4 weeks
0 3 * * 1 find ~/presence/logs -name "*.log" -size +10M \
  -exec mv {} {}.old \; -exec touch {} \;
```

Or configure Python's `RotatingFileHandler` in `config/config.yaml`:
```yaml
storage:
  log_max_bytes: 10485760    # 10 MB
  log_backup_count: 5
```

## Polling Interval Recommendation

| Interval | CPU impact | Freshness |
|----------|-----------|-----------|
| 60s      | Low       | 1 min lag |
| **90s**  | **Minimal** | **~1.5 min lag** ← recommended |
| 120s     | Negligible | 2 min lag |
| 300s     | None      | 5 min lag |

The ASUS router can handle SSH connections every 60s easily.
Do NOT go below 30s — it adds unnecessary CPU/battery load.

## Security Notes

- The daemon runs as your user account, NOT as root.
- SSH private key is read from `~/.ssh/id_ed25519_asus` (600 permissions).
- Secrets are stored in `.env`, not in the plist.
- The plist is in `~/Library/LaunchAgents/` (user scope), not system scope.
