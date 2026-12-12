"""PART G — CoolingWizard headless tests."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication

from app.ui.cooling_wizard import (
    COOLING_STEPS,
    MOUNTING_STEPS,
    CoolingWizard,
    csv_slow_source,
    synthetic_slow_source,
    synthetic_vib_source,
)


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_wizard_constructs(qapp, tmp_path: Path):
    wiz = CoolingWizard(
        motor_dir=tmp_path, motor_id="TEST",
        m_motor_kg=15.0, p_in_w=200.0,
        slow_source=synthetic_slow_source(),
        vib_source=synthetic_vib_source(),
    )
    # One page per cooling step + one per mounting step + one result page.
    assert wiz._stack.count() == len(COOLING_STEPS) + len(MOUNTING_STEPS) + 1
    # List has same number of rows.
    assert wiz._list.count() == wiz._stack.count()


def test_wizard_full_synthetic_run_produces_json(qapp, tmp_path: Path):
    # Three cooling levels with EQUAL P constant (varying hA) so P_thermal
    # should agree within CV < 15 % → AGREES verdict. hA values chosen so
    # τ = m·c/hA fits inside the 480 s wizard window (τ ≈ 125-250 s).
    hA_series = {"unobstructed": 60.0, "50pct": 40.0, "100pct": 30.0}
    wiz = CoolingWizard(
        motor_dir=tmp_path, motor_id="TEST_M",
        m_motor_kg=15.0, p_in_w=200.0,
        slow_source=synthetic_slow_source(hA=60.0),  # placeholder
        vib_source=synthetic_vib_source(rms_g=0.02),
    )
    # Drive each cooling step with the appropriate hA source
    for i, (key, _lbl) in enumerate(COOLING_STEPS):
        wiz._slow = synthetic_slow_source(hA=hA_series[key])
        wiz._run_cooling(key, i)
    for key, _lbl in MOUNTING_STEPS:
        # unbolted RMS 2x bolted → SENSITIVE (1.3 < r ≤ 2.5)
        wiz._vib = synthetic_vib_source(rms_g=0.02 if key == "bolted" else 0.04)
        wiz._run_mounting(key)
    wiz._finalise()

    out = tmp_path / "sub_study_d.json"
    assert out.exists()
    data = json.loads(out.read_text())
    assert data["motor_id"] == "TEST_M"
    assert len(data["cooling_runs"]) == 3
    # P_thermal ≈ 200 W across all levels (const P_electrical)
    ps = [r["p_in_thermal_w"] for r in data["cooling_runs"]
           if r["p_in_thermal_w"] is not None]
    assert len(ps) == 3
    for p in ps:
        assert 150 < p < 260, ps
    # CV < 15 % → AGREES verdict
    assert data["p_thermal_cv_pct"] is not None
    assert data["p_thermal_cv_pct"] < 15.0
    assert "AGREES" in data["p_thermal_agreement_verdict"]
    # Mounting ratio approximately 2.0 → SENSITIVE (1.3 < r ≤ 2.5)
    assert data["mounting_ratio"] is not None
    assert 1.5 < data["mounting_ratio"] <= 2.5
    assert "SENSITIVE" in data["mounting_verdict"]


def test_csv_slow_source_reads_per_motor_format(tmp_path):
    """D-100 Item 2: csv_slow_source ingests a real captured raw CSV
    (per-motor format) and yields SlowFrames the analysis can consume."""
    csv_path = tmp_path / "raw_noload.csv"
    # Synthetic captured trace — 60 rows at 5 Hz (12 s window), T_shaft
    # rising from 25 to 45 °C.
    with csv_path.open("w") as f:
        f.write("t_s,V,I,P,PF,T_fan,T_shaft,T_cable,state\n")
        for i in range(60):
            t = i * 0.2
            T = 25.0 + (i / 60.0) * 20.0
            f.write(f"{t},230.0,3.0,200.0,0.45,{T-2:.2f},{T:.2f},{T-1:.2f},steady\n")
    src = csv_slow_source(csv_path)
    frames = list(src(120, iec_rise_limit_k=105.0))
    assert len(frames) == 60
    assert abs(frames[0].t_s) < 1e-9
    assert 24.0 <= frames[0].T_shaft <= 26.0
    assert 44.0 <= frames[-1].T_shaft <= 46.0
    # D-151 (R3): the per-motor CSV has no TAMB column, so ambient is NOT
    # measured — NaN, never a 25 °C stand-in (the old assertion pinned the guess)
    import math
    assert all(math.isnan(f.T_amb) for f in frames)

def test_csv_slow_source_reads_daily_raw_format(tmp_path):
    from datetime import datetime, timedelta
    csv_path = tmp_path / "20260830.csv"
    t0 = datetime(2026, 8, 30, 16, 31, 40, tzinfo=None)
    with csv_path.open("w") as f:
        f.write("kktc_time,millis,V,I_pzem,P,PF,HZ,T_fan,T_shaft,T_cable,TAMB\n")
        for i in range(50):
            ts = (t0 + timedelta(seconds=i)).isoformat(timespec="milliseconds") + "+03:00"
            T = 25.0 + i * 0.3
            f.write(f"{ts},{i*200},230,1.5,300,0.9,50,"
                    f"{T-2:.2f},{T:.2f},{T-1:.2f},22.5\n")
    src = csv_slow_source(csv_path)
    frames = list(src(120, iec_rise_limit_k=105.0))
    assert len(frames) == 50
    assert abs(frames[0].T_amb - 22.5) < 0.01
    assert frames[-1].T_shaft > frames[0].T_shaft
