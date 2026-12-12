"""D-214 — mechanical-loss triangulation over three independent paths (rank-only, R4).

  1. P_fw from the variac sweep (electrical; app.noload_sweep)       higher = worse
  2. θ_mech = ΔT_shaft − mean(ΔT_fan, ΔT_cable) (thermal; EQ-21,
     app.thermal_attribution — the bearing-end probe vs the others)   higher = worse
  3. coast-down time after M0 (mechanical; EQ-47, app.coastdown)     SHORTER = worse
A path counts only within the same nameplate kW with ≥ 2 motors; a coast-down at
or below COAST_MIN_RESOLVED_S is at the window resolution → missing. The flag is
raised when ≥ 2 of 3 paths put the motor worst in its class; with fewer than 2
usable paths the answer is INSUFFICIENT DATA (R8), never "no problem".
Crest factor / kurtosis (app.vibration_metrics) are screening context only.
"""
from __future__ import annotations

from typing import Optional

COAST_MIN_RESOLVED_S = 1.0     # 2 windows of 0.5 s (D-214)
PATHS = (("p_fw_w", True), ("theta_mech_k", True), ("coast_s", False))


def triangulate(rows: dict[str, dict]) -> dict[str, dict]:
    """rows: motor → {"kw", "p_fw_w", "theta_mech_k", "coast_s"} (None = not measured)."""
    def val(r: dict, key: str) -> Optional[float]:
        v = r.get(key)
        if v is None:
            return None
        if key == "coast_s" and v <= COAST_MIN_RESOLVED_S:
            return None
        return float(v)

    out: dict[str, dict] = {}
    for m, r in rows.items():
        peers = {k: x for k, x in rows.items() if x.get("kw") is not None and x.get("kw") == r.get("kw")}
        paths = {}
        for key, high_bad in PATHS:
            mine = val(r, key)
            vals = {k: val(x, key) for k, x in peers.items()}
            vals = {k: v for k, v in vals.items() if v is not None}
            if mine is None or len(vals) < 2:
                paths[key] = "missing"
                continue
            worst = max(vals.values()) if high_bad else min(vals.values())
            paths[key] = "worst" if mine == worst else "not worst"
        usable = [p for p in paths.values() if p != "missing"]
        n_worst = sum(p == "worst" for p in usable)
        if len(usable) < 2:
            verdict = f"INSUFFICIENT DATA — {len(usable)} usable path(s) of 3 in a class of {len(peers)}"
        elif n_worst >= 2:
            verdict = f"MECHANICAL-LOSS SUSPECT — {n_worst} of {len(usable)} usable paths agree"
        else:
            verdict = f"no agreement ({n_worst} of {len(usable)} paths say worst)"
        out[m] = {"paths": paths, "verdict": verdict, "class_n": len(peers)}
    return out
