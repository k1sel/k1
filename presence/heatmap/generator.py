"""
Wi-Fi signal heatmap generator.

Creates an interpolated RSSI heatmap from manually collected measurements
(or measurements piped in from SSH wl rssi commands).

Method:
  - Input: N (x, y, rssi) data points (manually collected by walking
    around the apartment with a laptop/phone and measuring signal strength)
  - Interpolation: scipy RBF (Radial Basis Function) or griddata
  - Output: matplotlib PNG heatmap

IMPORTANT: This is an APPROXIMATE visualization based on sparse RSSI samples.
It does NOT perform radar imaging, human tracking, or RF tomography.
It shows approximate signal strength at measured locations, interpolated
to fill the apartment grid. Treat it as a rough coverage guide.

How to collect measurements:
  1. Stand at a location in your apartment
  2. On macOS: /System/Library/PrivateFrameworks/Apple80211.framework/
               Versions/Current/Resources/airport -I | grep agrCtlRSSI
     Or: python main.py heatmap add --x 2.5 --y 1.0 --rssi -62
  3. Collect 10–30 points for a useful heatmap
  4. python main.py generate-heatmap --output heatmap.png
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from models import RSSIMeasurement

logger = logging.getLogger(__name__)

try:
    import matplotlib
    matplotlib.use("Agg")  # non-interactive backend for headless use
    import matplotlib.pyplot as plt
    import matplotlib.colors as mcolors
    import numpy as np
    from scipy.interpolate import RBFInterpolator
    PLOT_AVAILABLE = True
except ImportError:
    PLOT_AVAILABLE = False


class HeatmapGenerator:
    """
    Generates Wi-Fi RSSI heatmaps from measured data points.

    Coordinate system: meters from apartment origin (bottom-left corner).
    Typical apartment: 8m × 6m = 48 sq-m → grid of 80×60 cells at 0.1m resolution.
    """

    def __init__(
        self,
        width_m: float = 10.0,
        height_m: float = 8.0,
        resolution: float = 0.1,           # meters per grid cell
        rssi_min: float = -90.0,
        rssi_max: float = -30.0,
        colormap: str = "RdYlGn",           # Red=weak, Green=strong
        router_pos: Optional[Tuple[float, float]] = None,
    ):
        self.width_m = width_m
        self.height_m = height_m
        self.resolution = resolution
        self.rssi_min = rssi_min
        self.rssi_max = rssi_max
        self.colormap = colormap
        self.router_pos = router_pos        # (x, y) of router in meters

    def generate(
        self,
        measurements: List[RSSIMeasurement],
        output_path: str = "heatmap/output/wifi_heatmap.png",
        title: str = "Wi-Fi Signal Heatmap",
        show_points: bool = True,
        show_labels: bool = True,
    ) -> str:
        """
        Generate heatmap PNG from measurements.

        Args:
            measurements: List of RSSIMeasurement data points
            output_path: Where to save the PNG
            title: Plot title
            show_points: Whether to mark measurement locations
            show_labels: Whether to show location labels

        Returns:
            Path to the generated PNG file.

        Raises:
            ImportError: if matplotlib/scipy/numpy not installed
            ValueError: if fewer than 3 measurements provided
        """
        if not PLOT_AVAILABLE:
            raise ImportError(
                "matplotlib, numpy, and scipy are required for heatmap generation.\n"
                "Install: pip install matplotlib numpy scipy"
            )

        if len(measurements) < 3:
            raise ValueError(
                f"Need at least 3 measurements for interpolation (got {len(measurements)}). "
                "Collect more data points by running: python main.py heatmap add"
            )

        # Ensure output directory exists
        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # Extract arrays
        xs = np.array([m.x for m in measurements])
        ys = np.array([m.y for m in measurements])
        rssis = np.array([m.rssi for m in measurements])

        logger.info(
            f"Generating heatmap from {len(measurements)} measurements "
            f"(RSSI range: {rssis.min():.0f} to {rssis.max():.0f} dBm)"
        )

        # Build interpolation grid
        grid_x = np.arange(0, self.width_m + self.resolution, self.resolution)
        grid_y = np.arange(0, self.height_m + self.resolution, self.resolution)
        GX, GY = np.meshgrid(grid_x, grid_y)
        grid_points = np.column_stack([GX.ravel(), GY.ravel()])

        # RBF interpolation with smoothing
        # kernel='thin_plate_spline' works well for smooth spatial data
        interp = RBFInterpolator(
            np.column_stack([xs, ys]),
            rssis,
            kernel="thin_plate_spline",
            smoothing=1.0,
        )
        grid_rssi = interp(grid_points).reshape(GX.shape)

        # Clip to valid RSSI range
        grid_rssi = np.clip(grid_rssi, self.rssi_min, self.rssi_max)

        # ── Plot ──────────────────────────────────────────────────────────────
        fig, ax = plt.subplots(figsize=(12, 9), dpi=120)

        # Background gradient
        im = ax.imshow(
            grid_rssi,
            origin="lower",
            extent=[0, self.width_m, 0, self.height_m],
            cmap=self.colormap,
            vmin=self.rssi_min,
            vmax=self.rssi_max,
            aspect="equal",
            alpha=0.85,
            interpolation="bilinear",
        )

        # Contour lines at signal quality thresholds
        contour_levels = [-80, -70, -65, -60, -55, -50]
        contour_levels = [l for l in contour_levels if self.rssi_min <= l <= self.rssi_max]
        if len(contour_levels) >= 2:
            cs = ax.contour(
                GX, GY, grid_rssi,
                levels=contour_levels,
                colors="white",
                linewidths=0.6,
                alpha=0.5,
            )
            ax.clabel(cs, fmt="%d dBm", fontsize=7, colors="white")

        # Measurement points
        if show_points:
            scatter = ax.scatter(
                xs, ys,
                c=rssis,
                cmap=self.colormap,
                vmin=self.rssi_min, vmax=self.rssi_max,
                s=80,
                edgecolors="black",
                linewidths=1.2,
                zorder=5,
            )
            if show_labels:
                for m in measurements:
                    if m.label:
                        ax.annotate(
                            m.label,
                            xy=(m.x, m.y),
                            xytext=(4, 4),
                            textcoords="offset points",
                            fontsize=7,
                            color="white",
                            fontweight="bold",
                        )

        # Router location
        if self.router_pos:
            rx, ry = self.router_pos
            ax.plot(rx, ry, "b^", markersize=14, label="Router", zorder=6)
            ax.annotate(
                "Router",
                xy=(rx, ry),
                xytext=(6, 6),
                textcoords="offset points",
                fontsize=8,
                color="blue",
                fontweight="bold",
            )

        # Colorbar
        cbar = fig.colorbar(im, ax=ax, shrink=0.7, pad=0.02)
        cbar.set_label("Signal Strength (dBm)", fontsize=9)
        cbar.ax.tick_params(labelsize=8)

        # Signal quality guide on colorbar
        quality_ticks = {-90: "Very Poor", -80: "Poor", -70: "Fair", -60: "Good", -50: "Excellent"}
        for rssi_val, label in quality_ticks.items():
            if self.rssi_min <= rssi_val <= self.rssi_max:
                norm_val = (rssi_val - self.rssi_min) / (self.rssi_max - self.rssi_min)
                cbar.ax.axhline(y=norm_val * len(grid_x), color='white', linewidth=0.5, alpha=0.6)

        # Grid and labels
        ax.set_xlabel("Distance (m)", fontsize=10)
        ax.set_ylabel("Distance (m)", fontsize=10)
        ax.set_title(
            f"{title}\n"
            f"{len(measurements)} measurement points · "
            f"Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            fontsize=11,
            pad=12,
        )
        ax.grid(True, linestyle=":", alpha=0.3, color="white")
        ax.set_xlim(0, self.width_m)
        ax.set_ylim(0, self.height_m)

        # Legend for signal quality zones
        legend_items = [
            plt.Rectangle((0, 0), 1, 1, fc="green", alpha=0.7),
            plt.Rectangle((0, 0), 1, 1, fc="yellow", alpha=0.7),
            plt.Rectangle((0, 0), 1, 1, fc="red", alpha=0.7),
        ]
        ax.legend(
            legend_items,
            ["Strong (≥-60 dBm)", "Fair (-70 dBm)", "Weak (≤-80 dBm)"],
            loc="upper right",
            fontsize=8,
        )

        # Footer note
        fig.text(
            0.5, 0.01,
            "⚠ Approximate visualization based on sampled RSSI measurements. "
            "Not radar imaging. Accuracy depends on measurement density.",
            ha="center", fontsize=7, color="gray",
        )

        plt.tight_layout(rect=[0, 0.03, 1, 1])
        plt.savefig(str(out_path), bbox_inches="tight", dpi=120)
        plt.close(fig)

        logger.info(f"Heatmap saved to {out_path}")
        return str(out_path)

    def summary_stats(self, measurements: List[RSSIMeasurement]) -> dict:
        """Return basic statistics about the measurement set."""
        if not measurements:
            return {}
        rssis = [m.rssi for m in measurements]
        import statistics
        return {
            "count": len(measurements),
            "rssi_min": min(rssis),
            "rssi_max": max(rssis),
            "rssi_mean": statistics.mean(rssis),
            "rssi_stdev": statistics.stdev(rssis) if len(rssis) > 1 else 0,
            "coverage_area_sqm": self._estimate_coverage(measurements),
        }

    def _estimate_coverage(self, measurements: List[RSSIMeasurement]) -> float:
        """Rough coverage area estimate (convex hull of measurement points)."""
        if len(measurements) < 3:
            return 0.0
        try:
            from scipy.spatial import ConvexHull
            import numpy as np
            pts = np.array([[m.x, m.y] for m in measurements])
            hull = ConvexHull(pts)
            return round(hull.volume, 1)  # 2D hull volume = area
        except Exception:
            return 0.0
