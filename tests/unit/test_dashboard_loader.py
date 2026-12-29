"""Wave 3 TDD unit tests for fast, pandas-free backend/services/dashboard_loader.py (AEGIS-P1-005)."""

from __future__ import annotations

import csv
import subprocess
import sys
import time
from pathlib import Path

from backend.services import dashboard_loader


def test_dashboard_loader_does_not_import_pandas_at_module_load():
    """Importing dashboard_loader must stay lightweight without pulling in pandas/openpyxl."""
    code = (
        "import sys; import backend.services.dashboard_loader; "
        "assert 'pandas' not in sys.modules, 'pandas should not be imported eagerly'; "
        "assert 'openpyxl' not in sys.modules, 'openpyxl should not be imported eagerly'"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_dashboard_loader_samples_from_csv_fast(tmp_path, monkeypatch):
    csv_path = tmp_path / "WELFake_Dataset.min.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["claim", "label"])
        for i in range(100):
            writer.writerow([f"Sample headline number {i}", i % 2])

    monkeypatch.setattr(dashboard_loader, "_DATA_DIR", str(tmp_path))
    dashboard_loader._reset_caches()

    t0 = time.perf_counter()
    claims = dashboard_loader.get_dashboard_claims_rotating(n=15, ttl_seconds=60)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert len(claims) == 15
    assert all(c["label"] in ("True", "False") and c["claim"] for c in claims)
    assert elapsed_ms < 250.0, f"CSV dashboard load took too long: {elapsed_ms:.1f}ms"
