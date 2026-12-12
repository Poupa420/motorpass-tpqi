"""D-222 — PZEM phase-error check with shop parts (court 2026-11-18, condition 1).

A motor run capacitor alone on the PZEM is a near-pure reactive load: its true
power is only its dielectric loss, P_true = tanδ·Q with tanδ small and ≥ 0.
Any real power the meter shows beyond that is the meter's (CT + ADC) phase
error: P_meas ≈ P_true + Q·Δφ  →  Δφ ≈ (P_meas − tanδ·Q) / Q.
With the dielectric loss unknown in [0, tanδ_max·Q], |Δφ| is bounded by
max(|P_meas|, |P_meas − tanδ_max·Q|) / Q, plus the meter's power resolution.

At a motor's no-load point the same error moves the measured P by Q_motor·Δφ,
so the strict bound subtracts Q_motor·|Δφ|_max (D-222). Gain error at PF = 1
is checked separately with the kettle (calibration panel A).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Optional

TAN_DELTA_MAX = 0.002     # UNSOURCED (D-222): polypropylene motor-run capacitors are typically ≤ 2·10⁻³ at 50 Hz
PZEM_P_RESOLUTION_W = 0.1  # SOURCED — PZEM-004T V3.0 datasheet §1.3 "Resolution: 0.1W"


def phase_error_bound(p_meas_w: float, v_v: float, i_a: float,
                      tan_delta_max: float = TAN_DELTA_MAX) -> dict:
    """|Δφ|_max (rad) from a capacitor-alone reading."""
    s = v_v * i_a
    if s <= 0:
        raise ValueError("no apparent power — the capacitor was not energised")
    q = math.sqrt(max(s * s - p_meas_w * p_meas_w, 0.0))
    lo, hi = p_meas_w - tan_delta_max * q, p_meas_w
    dphi = (max(abs(lo), abs(hi)) + PZEM_P_RESOLUTION_W) / q
    return {"p_meas_w": p_meas_w, "v_v": v_v, "i_a": i_a, "q_var": round(q, 1),
            "tan_delta_max": tan_delta_max, "dphi_max_rad": dphi,
            "dphi_max_deg": round(math.degrees(dphi), 3)}


def latest_check(data_root: Path) -> Optional[dict]:
    files = sorted((Path(data_root) / "calibration").glob("phase_check_*.json"))
    if not files:
        return None
    try:
        return json.loads(files[-1].read_text())
    except (OSError, ValueError):
        return None


def phase_term_w(v_v: float, i_a: float, p_w: float, dphi_rad: float) -> float:
    """Worst-case real-power error Q·|Δφ| at an operating point."""
    q = math.sqrt(max((v_v * i_a) ** 2 - p_w * p_w, 0.0))
    return q * abs(dphi_rad)
