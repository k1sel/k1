"""
Tests for heatmap measurement collection and generation.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from models import RSSIMeasurement


class TestRSSIMeasurements:
    """Tests for measurement data model and helpers."""

    def test_measurement_creation(self):
        m = RSSIMeasurement(x=2.5, y=3.0, rssi=-65.0, timestamp=datetime.now())
        assert m.x == 2.5
        assert m.y == 3.0
        assert m.rssi == -65.0

    def test_measurement_with_label(self):
        m = RSSIMeasurement(
            x=5.0, y=4.0, rssi=-72.0, timestamp=datetime.now(),
            label="bedroom", source_mac="aa:bb:cc:dd:ee:ff"
        )
        assert m.label == "bedroom"
        assert m.source_mac == "aa:bb:cc:dd:ee:ff"


class TestHeatmapGenerator:
    """Tests for heatmap generation (requires matplotlib/scipy)."""

    @pytest.fixture
    def sample_measurements(self):
        return [
            RSSIMeasurement(x=1.0, y=1.0, rssi=-45.0, timestamp=datetime.now(), label="A"),
            RSSIMeasurement(x=5.0, y=1.0, rssi=-60.0, timestamp=datetime.now(), label="B"),
            RSSIMeasurement(x=9.0, y=1.0, rssi=-75.0, timestamp=datetime.now(), label="C"),
            RSSIMeasurement(x=1.0, y=5.0, rssi=-55.0, timestamp=datetime.now(), label="D"),
            RSSIMeasurement(x=5.0, y=5.0, rssi=-58.0, timestamp=datetime.now(), label="E"),
            RSSIMeasurement(x=9.0, y=5.0, rssi=-70.0, timestamp=datetime.now(), label="F"),
        ]

    def test_too_few_measurements_raises(self):
        try:
            from heatmap.generator import HeatmapGenerator, PLOT_AVAILABLE
        except ImportError:
            pytest.skip("matplotlib/scipy not available")
        if not PLOT_AVAILABLE:
            pytest.skip("matplotlib/scipy not installed")
        gen = HeatmapGenerator()
        with pytest.raises(ValueError, match="at least 3"):
            gen.generate(
                [RSSIMeasurement(x=1.0, y=1.0, rssi=-50.0, timestamp=datetime.now())],
                output_path="/tmp/test_heatmap.png",
            )

    def test_generate_creates_file(self, sample_measurements, tmp_path):
        try:
            from heatmap.generator import HeatmapGenerator, PLOT_AVAILABLE
        except ImportError:
            pytest.skip("matplotlib/scipy not available")
        if not PLOT_AVAILABLE:
            pytest.skip("matplotlib/scipy not installed")
        out = str(tmp_path / "test_heatmap.png")
        gen = HeatmapGenerator(width_m=10, height_m=6)
        result = gen.generate(sample_measurements, output_path=out)
        assert Path(result).exists()
        assert Path(result).stat().st_size > 10_000  # reasonable PNG size

    def test_summary_stats(self, sample_measurements):
        try:
            from heatmap.generator import HeatmapGenerator
        except ImportError:
            pytest.skip("matplotlib/scipy not available")
        gen = HeatmapGenerator()
        stats = gen.summary_stats(sample_measurements)
        assert stats["count"] == 6
        assert stats["rssi_min"] == -75.0
        assert stats["rssi_max"] == -45.0
        assert -75.0 <= stats["rssi_mean"] <= -45.0

    def test_summary_stats_empty(self):
        try:
            from heatmap.generator import HeatmapGenerator
        except ImportError:
            pytest.skip("matplotlib/scipy not available")
        gen = HeatmapGenerator()
        assert gen.summary_stats([]) == {}


class TestDBMeasurements:
    """Integration test: store and retrieve measurements via DB."""

    def test_add_and_retrieve(self):
        from tests.fixtures import temp_db
        db = temp_db()
        m = RSSIMeasurement(x=3.0, y=4.0, rssi=-62.0, timestamp=datetime.now(), label="office")
        db.add_rssi_measurement(m)
        retrieved = db.get_rssi_measurements()
        assert len(retrieved) == 1
        assert retrieved[0].rssi == -62.0
        assert retrieved[0].label == "office"

    def test_clear_measurements(self):
        from tests.fixtures import temp_db
        db = temp_db()
        for i in range(5):
            db.add_rssi_measurement(
                RSSIMeasurement(x=float(i), y=0.0, rssi=-50.0, timestamp=datetime.now())
            )
        n = db.clear_rssi_measurements()
        assert n == 5
        assert len(db.get_rssi_measurements()) == 0
