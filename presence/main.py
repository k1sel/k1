#!/usr/bin/env python3
"""
Apartment Presence Detection System
Main CLI entry point.

Usage:
  python main.py scan-now
  python main.py list-devices
  python main.py mark-known aa:bb:cc:dd:ee:ff --alias "My iPhone" --type phone
  python main.py occupancy-status
  python main.py history
  python main.py generate-heatmap
  python main.py heatmap add --x 2.5 --y 1.0 --label "bedroom"
  python main.py daemon              # run continuous polling loop
  python main.py export-report
  python main.py test-alerts

Run in demo mode (no router required):
  python main.py --mock scan-now
  python main.py --mock --scenario away occupancy-status
"""

from __future__ import annotations

import logging
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

# Ensure project root is on sys.path for absolute imports
sys.path.insert(0, str(Path(__file__).parent))

import click
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table
from rich import box
from rich.panel import Panel
from rich.text import Text
from rich import print as rprint

from models import (
    AlertSeverity,
    DeviceType,
    DeviceTrust,
    EventType,
    PresenceStateEnum,
    RSSIMeasurement,
)
from storage.database import Database
from detection.device_registry import DeviceRegistry
from detection.presence_engine import PresenceEngine
from alerts.manager import AlertManager

load_dotenv()

console = Console()
logger = logging.getLogger("presence")


# ─── App Context ──────────────────────────────────────────────────────────────


class AppContext:
    """Lazily initialized application context shared across commands."""

    def __init__(self, mock: bool = False, scenario: str = "home", verbose: bool = False):
        self.mock = mock
        self.scenario = scenario
        self.verbose = verbose
        self._db: Optional[Database] = None
        self._registry: Optional[DeviceRegistry] = None
        self._engine: Optional[PresenceEngine] = None
        self._alert_manager: Optional[AlertManager] = None

    @property
    def db(self) -> Database:
        if self._db is None:
            db_path = os.getenv("DB_PATH", "database/presence.db")
            self._db = Database(db_path)
        return self._db

    @property
    def registry(self) -> DeviceRegistry:
        if self._registry is None:
            config_path = os.getenv("KNOWN_DEVICES_PATH", "config/known_devices.yaml")
            self._registry = DeviceRegistry(self.db, config_path)
        return self._registry

    @property
    def engine(self) -> PresenceEngine:
        if self._engine is None:
            self._engine = PresenceEngine(
                occupied_threshold=int(os.getenv("OCCUPIED_THRESHOLD", "65")),
                empty_threshold=int(os.getenv("EMPTY_THRESHOLD", "30")),
            )
            last = self.db.get_latest_presence_state()
            self._engine.seed_from_db(last)
        return self._engine

    @property
    def alert_manager(self) -> AlertManager:
        if self._alert_manager is None:
            notifiers = _build_notifiers()
            self._alert_manager = AlertManager(
                db=self.db,
                notifiers=notifiers,
                unknown_persist_minutes=int(os.getenv("UNKNOWN_PERSIST_MINUTES", "10")),
            )
        return self._alert_manager

    def get_collector(self):
        if self.mock:
            from collector.mock_collector import MockCollector
            return MockCollector(scenario=self.scenario)

        host = os.getenv("ROUTER_HOST", "192.168.50.1")
        use_ssh = os.getenv("ROUTER_SSH_KEY") or os.getenv("ROUTER_PASSWORD")

        if use_ssh:
            from collector.ssh_collector import SSHCollector
            return SSHCollector(
                host=host,
                username=os.getenv("ROUTER_USER", "admin"),
                key_file=os.getenv("ROUTER_SSH_KEY") or None,
                password=os.getenv("ROUTER_PASSWORD") or None,
                port=int(os.getenv("ROUTER_SSH_PORT", "22")),
            )
        else:
            from collector.api_collector import APICollector
            return APICollector(
                host=host,
                username=os.getenv("ROUTER_USER", "admin"),
                password=os.getenv("ROUTER_PASSWORD", ""),
            )


def _build_notifiers() -> list:
    """Build configured alert notifiers from environment."""
    notifiers = []

    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if token and chat_id:
        from alerts.telegram_notifier import TelegramNotifier
        min_sev_str = os.getenv("TELEGRAM_MIN_SEVERITY", "info").lower()
        min_sev = {
            "info": AlertSeverity.INFO,
            "warning": AlertSeverity.WARNING,
            "critical": AlertSeverity.CRITICAL,
        }.get(min_sev_str, AlertSeverity.INFO)
        notifiers.append(
            TelegramNotifier(
                bot_token=token,
                chat_id=chat_id,
                min_severity=min_sev,
                rate_limit_seconds=int(os.getenv("ALERT_RATE_LIMIT_SECONDS", "60")),
            )
        )

    if os.getenv("MACOS_NOTIFICATIONS", "true").lower() == "true":
        from alerts.macos_notifier import MacOSNotifier
        notifiers.append(MacOSNotifier())

    return notifiers


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    log_dir = Path(os.getenv("LOG_DIR", "logs"))
    log_dir.mkdir(exist_ok=True)
    log_file = log_dir / "presence.log"

    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.FileHandler(log_file, encoding="utf-8"),
            logging.StreamHandler(sys.stdout) if verbose else logging.NullHandler(),
        ],
    )


# ─── CLI Root ─────────────────────────────────────────────────────────────────


@click.group(invoke_without_command=True)
@click.option("--mock", is_flag=True, envvar="MOCK_MODE",
              help="Use mock router data (no router required)")
@click.option("--scenario", default="home", envvar="MOCK_SCENARIO",
              type=click.Choice(["home", "away", "mixed", "chaos"]),
              help="Mock scenario (only with --mock)")
@click.option("--verbose", "-v", is_flag=True, envvar="VERBOSE",
              help="Enable debug logging")
@click.pass_context
def cli(ctx, mock, scenario, verbose):
    """🏠 Apartment Presence Detection & Wi-Fi Analytics"""
    _setup_logging(verbose)
    ctx.ensure_object(dict)
    ctx.obj = AppContext(mock=mock, scenario=scenario, verbose=verbose)

    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


# ─── scan-now ─────────────────────────────────────────────────────────────────


@cli.command("scan-now")
@click.pass_obj
def scan_now(ctx: AppContext):
    """Run a single router scan and display results."""
    collector = ctx.get_collector()
    with console.status("[bold green]Scanning router..."):
        try:
            scan = collector.collect()
        except Exception as exc:
            console.print(f"[red]Scan failed: {exc}[/red]")
            sys.exit(1)
        finally:
            collector.close()

    scan = ctx.registry.enrich(scan)
    presence = ctx.engine.evaluate(scan)
    ctx.db.log_scan(scan)
    ctx.db.log_presence_state(presence)
    ctx.alert_manager.process(scan, presence)

    # Display presence state
    state_colors = {"OCCUPIED": "green", "EMPTY": "blue", "UNKNOWN": "yellow"}
    state_icons = {"OCCUPIED": "🏠", "EMPTY": "🌙", "UNKNOWN": "❓"}
    color = state_colors[presence.state.value]
    icon = state_icons[presence.state.value]
    console.print(Panel(
        f"[bold {color}]{icon} {presence.state.value}[/bold {color}]\n"
        f"Confidence: [bold]{presence.confidence}%[/bold]\n"
        f"{presence.reason}",
        title="[bold]Presence State[/bold]",
        border_style=color,
    ))

    # Device table
    if scan.devices:
        table = Table(title=f"Devices ({scan.total_count})", box=box.ROUNDED)
        table.add_column("Status", width=4, justify="center")
        table.add_column("Name / Alias", style="bold")
        table.add_column("MAC", style="dim")
        table.add_column("IP")
        table.add_column("Signal", justify="right")
        table.add_column("Trust", justify="center")
        table.add_column("Sources")

        for d in sorted(scan.devices, key=lambda x: (-x.presence_weight, x.display_name)):
            trust_badge = {
                DeviceTrust.TRUSTED: "[green]trusted[/green]",
                DeviceTrust.UNKNOWN: "[yellow]unknown[/yellow]",
                DeviceTrust.BLOCKED: "[red]blocked[/red]",
            }[d.trust]
            wifi_icon = "📶" if d.is_associated else "💤"
            rssi_str = f"{d.rssi} dBm" if d.rssi is not None else "—"
            table.add_row(
                wifi_icon,
                d.display_name,
                d.mac,
                d.ip or "—",
                rssi_str,
                trust_badge,
                ", ".join(d.sources),
            )
        console.print(table)

    console.print(
        f"[dim]Scan completed in {scan.scan_duration_ms:.0f}ms "
        f"({scan.source} mode) · {scan.timestamp.strftime('%H:%M:%S')}[/dim]"
    )


# ─── list-devices ─────────────────────────────────────────────────────────────


@cli.command("list-devices")
@click.option("--trust", type=click.Choice(["trusted", "unknown", "blocked", "all"]),
              default="all", help="Filter by trust level")
@click.option("--sort", type=click.Choice(["last_seen", "alias", "mac"]),
              default="last_seen")
@click.pass_obj
def list_devices(ctx: AppContext, trust, sort):
    """List all devices in the registry."""
    devices = ctx.db.get_all_devices()

    if trust != "all":
        devices = [d for d in devices if d.trust.value == trust]

    if sort == "alias":
        devices.sort(key=lambda d: (d.alias or d.mac).lower())
    elif sort == "mac":
        devices.sort(key=lambda d: d.mac)
    # default: already sorted by last_seen from DB

    table = Table(
        title=f"Device Registry ({len(devices)} devices)",
        box=box.ROUNDED,
        show_lines=True,
    )
    table.add_column("#", width=4, justify="right", style="dim")
    table.add_column("Alias / Name", style="bold", min_width=20)
    table.add_column("MAC Address", style="dim")
    table.add_column("IP", min_width=14)
    table.add_column("Trust", justify="center")
    table.add_column("Type", justify="center")
    table.add_column("Weight", justify="right")
    table.add_column("Last Seen")
    table.add_column("Owner")

    trust_styles = {
        "trusted": "bold green",
        "unknown": "yellow",
        "blocked": "bold red",
    }

    for i, d in enumerate(devices, 1):
        last_seen_str = (
            d.last_seen.strftime("%m-%d %H:%M") if d.last_seen else "never"
        )
        style = trust_styles.get(d.trust.value, "")
        table.add_row(
            str(i),
            d.display_name,
            d.mac,
            d.ip or "—",
            f"[{style}]{d.trust.value}[/{style}]" if style else d.trust.value,
            d.device_type.value,
            str(d.presence_weight) if d.presence_weight else "—",
            last_seen_str,
            d.owner or "—",
        )

    console.print(table)


# ─── mark-known ───────────────────────────────────────────────────────────────


@cli.command("mark-known")
@click.argument("mac")
@click.option("--alias", "-a", required=True, help="Friendly name for the device")
@click.option("--owner", "-o", help="Owner name (e.g., 'Alex')")
@click.option("--type", "device_type", default="unknown",
              type=click.Choice([t.value for t in DeviceType]),
              help="Device type (affects presence weight)")
@click.option("--weight", type=int, default=None,
              help="Manual presence weight override (0-100)")
@click.option("--notes", help="Optional notes")
@click.pass_obj
def mark_known(ctx: AppContext, mac, alias, owner, device_type, weight, notes):
    """Mark a device as trusted/known."""
    ctx.registry.mark_known(
        mac=mac,
        alias=alias,
        owner=owner,
        device_type=device_type,
        presence_weight=weight,
        notes=notes,
    )
    console.print(f"[green]✓[/green] Marked [bold]{mac}[/bold] as trusted: [bold]{alias}[/bold]")
    if device_type != "unknown":
        console.print(f"  Type: {device_type}")


# ─── mark-unknown ─────────────────────────────────────────────────────────────


@cli.command("mark-unknown")
@click.argument("mac")
@click.pass_obj
def mark_unknown_cmd(ctx: AppContext, mac):
    """Reset a device back to unknown/untrusted."""
    ctx.registry.mark_unknown(mac)
    console.print(f"[yellow]↩[/yellow] Reset [bold]{mac}[/bold] to unknown")


# ─── occupancy-status ─────────────────────────────────────────────────────────


@cli.command("occupancy-status")
@click.pass_obj
def occupancy_status(ctx: AppContext):
    """Show current occupancy state from database."""
    state = ctx.db.get_latest_presence_state()
    stats = ctx.db.get_stats()

    if not state:
        console.print("[yellow]No presence data yet. Run 'scan-now' first.[/yellow]")
        return

    age_sec = (datetime.now() - state.timestamp).total_seconds()
    age_str = _format_age(age_sec)

    state_colors = {"OCCUPIED": "green", "EMPTY": "blue", "UNKNOWN": "yellow"}
    state_icons = {"OCCUPIED": "🏠", "EMPTY": "🌙", "UNKNOWN": "❓"}
    color = state_colors[state.state.value]
    icon = state_icons[state.state.value]

    panel_text = (
        f"[bold {color}]{icon} {state.state.value}[/bold {color}]\n"
        f"Confidence: [bold]{state.confidence}%[/bold]\n"
        f"Reason: {state.reason}\n"
        f"Last updated: [dim]{state.timestamp.strftime('%Y-%m-%d %H:%M:%S')} ({age_str} ago)[/dim]\n"
        f"\n"
        f"Trusted present: {', '.join(state.trusted_present) or 'none'}\n"
        f"Unknown present: {len(state.unknown_present)} device(s)"
    )
    console.print(Panel(panel_text, title="[bold]Occupancy Status[/bold]", border_style=color))

    # Quick stats
    console.print(
        f"[dim]Registry: {stats['devices']['trusted']} trusted, "
        f"{stats['devices']['unknown']} unknown devices · "
        f"{stats['scans_total']} scans total[/dim]"
    )


# ─── history ──────────────────────────────────────────────────────────────────


@cli.command("history")
@click.option("--hours", default=24, help="Hours of history to show")
@click.option("--events", is_flag=True, help="Show events instead of presence states")
@click.option("--limit", default=50, help="Maximum records to show")
@click.pass_obj
def history(ctx: AppContext, hours, events, limit):
    """Show presence history or recent events."""
    if events:
        records = ctx.db.get_events(limit=limit)
        table = Table(title=f"Recent Events (last {limit})", box=box.ROUNDED)
        table.add_column("Time", style="dim")
        table.add_column("Type", style="bold")
        table.add_column("Severity")
        table.add_column("Message")
        table.add_column("MAC", style="dim")

        sev_styles = {"info": "blue", "warning": "yellow", "critical": "red"}
        for r in records:
            sev = r["severity"]
            table.add_row(
                r["timestamp"][:16],
                r["event_type"].replace("_", " ").title(),
                f"[{sev_styles.get(sev, '')}]{sev}[/{sev_styles.get(sev, '')}]",
                (r["message"] or "")[:60],
                r["mac"] or "—",
            )
        console.print(table)
    else:
        records = ctx.db.get_presence_history(hours=hours)
        table = Table(title=f"Presence History (last {hours}h)", box=box.ROUNDED)
        table.add_column("Time", style="dim")
        table.add_column("State", style="bold", justify="center")
        table.add_column("Confidence", justify="right")
        table.add_column("Changed", justify="center")
        table.add_column("Reason")

        state_styles = {"OCCUPIED": "green", "EMPTY": "blue", "UNKNOWN": "yellow"}
        for r in records:
            s = r["state"]
            style = state_styles.get(s, "")
            table.add_row(
                r["timestamp"][:16],
                f"[{style}]{s}[/{style}]" if style else s,
                f"{r['confidence']}%",
                "✓" if r["state_changed"] else "",
                (r["reason"] or "")[:60],
            )
        console.print(table)


# ─── generate-heatmap ─────────────────────────────────────────────────────────


@cli.command("generate-heatmap")
@click.option("--output", default="heatmap/output/wifi_heatmap.png",
              help="Output PNG path")
@click.option("--width", default=10.0, type=float, help="Apartment width in meters")
@click.option("--height", default=8.0, type=float, help="Apartment height in meters")
@click.option("--router-x", default=None, type=float, help="Router X position (meters)")
@click.option("--router-y", default=None, type=float, help="Router Y position (meters)")
@click.option("--title", default="Wi-Fi Signal Heatmap", help="Plot title")
@click.pass_obj
def generate_heatmap(ctx: AppContext, output, width, height, router_x, router_y, title):
    """Generate Wi-Fi signal heatmap from collected measurements."""
    from heatmap.generator import HeatmapGenerator

    measurements = ctx.db.get_rssi_measurements()
    if not measurements:
        console.print(
            "[yellow]No RSSI measurements found.[/yellow]\n"
            "Collect data first:\n"
            "  [bold]python main.py heatmap add --x 2.5 --y 1.0 --label bedroom[/bold]\n"
            "Or add sample data:\n"
            "  [bold]python main.py heatmap demo[/bold]"
        )
        return

    router_pos = (router_x, router_y) if router_x is not None else None

    gen = HeatmapGenerator(
        width_m=width,
        height_m=height,
        router_pos=router_pos,
    )

    try:
        with console.status("[bold green]Generating heatmap..."):
            out = gen.generate(measurements, output_path=output, title=title)
        stats = gen.summary_stats(measurements)
        console.print(f"[green]✓[/green] Heatmap saved to [bold]{out}[/bold]")
        console.print(
            f"  {stats['count']} measurements · "
            f"RSSI: {stats['rssi_min']:.0f} to {stats['rssi_max']:.0f} dBm · "
            f"Mean: {stats['rssi_mean']:.1f} dBm"
        )
    except (ImportError, ValueError) as exc:
        console.print(f"[red]Heatmap generation failed: {exc}[/red]")


# ─── heatmap sub-commands ─────────────────────────────────────────────────────


@cli.group("heatmap")
def heatmap_group():
    """Wi-Fi heatmap measurement tools."""


@heatmap_group.command("add")
@click.option("--x", required=True, type=float, help="X position in meters from origin")
@click.option("--y", required=True, type=float, help="Y position in meters from origin")
@click.option("--rssi", type=int, default=None,
              help="RSSI in dBm (auto-detected on macOS if omitted)")
@click.option("--label", default=None, help="Location label (e.g., 'bedroom')")
@click.option("--ap-mac", default=None, help="Access point MAC (for multi-AP setups)")
@click.pass_obj
def heatmap_add(ctx: AppContext, x, y, rssi, label, ap_mac):
    """Add an RSSI measurement point."""
    from heatmap.measurements import collect_measurement_interactive
    try:
        m = collect_measurement_interactive(
            x=x, y=y, rssi=rssi, label=label, source_mac=ap_mac
        )
        ctx.db.add_rssi_measurement(m)
        console.print(
            f"[green]✓[/green] Measurement added: "
            f"({x}m, {y}m) = [bold]{m.rssi} dBm[/bold]"
            + (f" — {label}" if label else "")
        )
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")


@heatmap_group.command("list")
@click.pass_obj
def heatmap_list(ctx: AppContext):
    """List all RSSI measurements."""
    measurements = ctx.db.get_rssi_measurements()
    if not measurements:
        console.print("[yellow]No measurements recorded yet.[/yellow]")
        return

    table = Table(title=f"RSSI Measurements ({len(measurements)})", box=box.ROUNDED)
    table.add_column("#", justify="right", style="dim")
    table.add_column("X (m)", justify="right")
    table.add_column("Y (m)", justify="right")
    table.add_column("RSSI (dBm)", justify="right", style="bold")
    table.add_column("Quality")
    table.add_column("Label")
    table.add_column("Time", style="dim")

    for i, m in enumerate(measurements, 1):
        quality = _rssi_quality(m.rssi)
        table.add_row(
            str(i),
            f"{m.x:.1f}",
            f"{m.y:.1f}",
            str(int(m.rssi)),
            quality,
            m.label or "—",
            m.timestamp.strftime("%m-%d %H:%M"),
        )
    console.print(table)


@heatmap_group.command("clear")
@click.confirmation_option(prompt="Delete all RSSI measurements?")
@click.pass_obj
def heatmap_clear(ctx: AppContext):
    """Delete all RSSI measurements."""
    n = ctx.db.clear_rssi_measurements()
    console.print(f"[yellow]Deleted {n} measurements[/yellow]")


@heatmap_group.command("demo")
@click.pass_obj
def heatmap_demo(ctx: AppContext):
    """Load sample RSSI measurements (demo/test only)."""
    import math
    demo_points = [
        # Near router (strong signal)
        (2.0, 6.0, -42, "router area"),
        (2.5, 5.5, -45, "living room"),
        (3.0, 5.0, -48, "living room"),
        (1.5, 6.5, -50, "near router"),
        # Mid-range
        (5.0, 5.0, -58, "hallway"),
        (5.0, 3.0, -62, "bedroom door"),
        (7.0, 5.0, -65, "kitchen"),
        (1.0, 4.0, -60, "sofa area"),
        (3.0, 3.0, -55, "study"),
        # Far rooms
        (8.0, 2.0, -72, "bedroom corner"),
        (8.5, 6.5, -70, "kitchen far"),
        (0.5, 1.5, -68, "bathroom"),
        (6.0, 1.0, -75, "bedroom far"),
        (9.0, 4.0, -78, "far wall"),
        # Dead zones
        (9.5, 7.5, -85, "corner far"),
        (9.5, 0.5, -82, "bedroom dead zone"),
    ]
    count = 0
    for x, y, rssi, label in demo_points:
        ctx.db.add_rssi_measurement(RSSIMeasurement(
            x=x, y=y, rssi=float(rssi), timestamp=datetime.now(), label=label
        ))
        count += 1
    console.print(
        f"[green]✓[/green] Added {count} demo measurements. "
        "Now run: [bold]python main.py generate-heatmap[/bold]"
    )


# ─── export-report ────────────────────────────────────────────────────────────


@cli.command("export-report")
@click.option("--output", default=None, help="Output file path (default: auto-named)")
@click.option("--hours", default=24, type=int, help="Hours of history to include")
@click.pass_obj
def export_report(ctx: AppContext, output, hours):
    """Export a JSON analytics report."""
    import json

    stats = ctx.db.get_stats()
    presence_history = ctx.db.get_presence_history(hours=hours)
    recent_events = ctx.db.get_events(limit=200)
    trusted_devices = ctx.db.get_trusted_devices()

    report = {
        "generated_at": datetime.now().isoformat(),
        "period_hours": hours,
        "stats": stats,
        "trusted_devices": [
            {
                "mac": d.mac,
                "alias": d.alias,
                "owner": d.owner,
                "device_type": d.device_type.value,
                "presence_weight": d.presence_weight,
                "last_seen": d.last_seen.isoformat() if d.last_seen else None,
            }
            for d in trusted_devices
        ],
        "presence_history": presence_history,
        "recent_events": recent_events,
    }

    if output is None:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        output = f"logs/report_{ts}.json"

    Path(output).parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w") as f:
        json.dump(report, f, indent=2, default=str)

    console.print(f"[green]✓[/green] Report saved to [bold]{output}[/bold]")


# ─── daemon ───────────────────────────────────────────────────────────────────


@cli.command("daemon")
@click.option("--interval", default=90, type=int,
              help="Polling interval in seconds (default: 90)")
@click.option("--once", is_flag=True, help="Run one cycle and exit (used by launchd)")
@click.pass_obj
def daemon(ctx: AppContext, interval, once):
    """
    Run continuous presence polling.
    Intended to be managed by launchd (see launchd/ directory).
    """
    console.print(
        f"[bold green]🏠 Presence Monitor Daemon[/bold green]\n"
        f"Polling every {interval}s · "
        f"{'mock mode' if ctx.mock else 'live mode'} · "
        f"Press Ctrl+C to stop"
    )

    collector = ctx.get_collector()

    def run_cycle():
        try:
            scan = collector.collect()
        except Exception as exc:
            logger.error(f"Scan failed: {exc}")
            from models import ScanResult
            scan = ScanResult(
                timestamp=datetime.now(),
                devices=[],
                scan_duration_ms=0,
                router_reachable=False,
                error=str(exc),
                source="error",
            )

        scan = ctx.registry.enrich(scan)
        presence = ctx.engine.evaluate(scan)
        ctx.db.log_scan(scan)
        ctx.db.log_presence_state(presence)
        ctx.alert_manager.process(scan, presence)

        state_icons = {"OCCUPIED": "🏠", "EMPTY": "🌙", "UNKNOWN": "❓"}
        icon = state_icons[presence.state.value]
        console.print(
            f"[dim]{datetime.now().strftime('%H:%M:%S')}[/dim] "
            f"{icon} [bold]{presence.state.value}[/bold] "
            f"({presence.confidence}%) · "
            f"{scan.associated_count} Wi-Fi · "
            f"{scan.total_count} total devices"
        )

    try:
        run_cycle()
        if once:
            return

        while True:
            time.sleep(interval)
            run_cycle()

    except KeyboardInterrupt:
        console.print("\n[yellow]Daemon stopped[/yellow]")
    finally:
        collector.close()


# ─── test-alerts ─────────────────────────────────────────────────────────────


@cli.command("test-alerts")
@click.pass_obj
def test_alerts(ctx: AppContext):
    """Send test notifications to all configured notifiers."""
    notifiers = _build_notifiers()
    if not notifiers:
        console.print(
            "[yellow]No notifiers configured.[/yellow]\n"
            "Set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID in .env to enable Telegram."
        )
        return

    for notifier in notifiers:
        name = type(notifier).__name__
        try:
            ok = notifier.test_connection()
            if ok:
                console.print(f"[green]✓[/green] {name}: test message sent")
            else:
                console.print(f"[red]✗[/red] {name}: test failed")
        except Exception as exc:
            console.print(f"[red]✗[/red] {name}: {exc}")


# ─── router-info ──────────────────────────────────────────────────────────────


@cli.command("router-info")
@click.pass_obj
def router_info(ctx: AppContext):
    """Query router metadata via SSH (model, firmware, uptime)."""
    if ctx.mock:
        console.print("[yellow]Router info not available in mock mode[/yellow]")
        return

    key = os.getenv("ROUTER_SSH_KEY")
    pwd = os.getenv("ROUTER_PASSWORD")
    if not (key or pwd):
        console.print("[yellow]No SSH credentials in .env[/yellow]")
        return

    from collector.ssh_collector import SSHCollector
    collector = SSHCollector(
        host=os.getenv("ROUTER_HOST", "192.168.50.1"),
        username=os.getenv("ROUTER_USER", "admin"),
        key_file=key,
        password=pwd,
    )
    try:
        info = collector.get_router_info()
        table = Table(title="Router Info", box=box.ROUNDED)
        table.add_column("Key", style="bold")
        table.add_column("Value")
        for k, v in info.items():
            table.add_row(k, v)
        console.print(table)
    except Exception as exc:
        console.print(f"[red]Failed to query router: {exc}[/red]")
    finally:
        collector.close()


# ─── prune ────────────────────────────────────────────────────────────────────


@cli.command("prune")
@click.option("--days", default=30, type=int, help="Keep this many days of data")
@click.pass_obj
def prune(ctx: AppContext, days):
    """Remove old events and scan records from the database."""
    e, s = ctx.db.prune_old_data(keep_days=days)
    console.print(
        f"[green]✓[/green] Pruned {e} events and {s} scan records older than {days} days"
    )


# ─── Utilities ────────────────────────────────────────────────────────────────


def _format_age(seconds: float) -> str:
    if seconds < 60:
        return f"{int(seconds)}s"
    if seconds < 3600:
        return f"{int(seconds/60)}m"
    return f"{int(seconds/3600)}h {int((seconds%3600)/60)}m"


def _rssi_quality(rssi: float) -> str:
    if rssi >= -50:
        return "[green]Excellent[/green]"
    if rssi >= -60:
        return "[green]Good[/green]"
    if rssi >= -70:
        return "[yellow]Fair[/yellow]"
    if rssi >= -80:
        return "[orange1]Poor[/orange1]"
    return "[red]Very Poor[/red]"


if __name__ == "__main__":
    cli()
