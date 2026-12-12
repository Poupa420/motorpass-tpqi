"""Build identity + a session record from an existing DDMMYYYY#N motor folder (read-only). D-233."""

from __future__ import annotations

import json
from pathlib import Path

from tpqi_reports import analysis as A

from . import card as C

WORKSHOP = "HASTEKNIK-KKTC"
STATION_2026_10 = "bench-2026-10 (before the MotorPass station)"
METER_2026_10 = "PZEM-004T v3, USB (D-156 unit)"


def _j(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def identity_from_folder(folder: Path) -> dict:
    npl = _j(folder / "nameplate.json")
    ins = _j(folder / "inspection.json")
    manu = npl.get("manufacturer")
    manu = None if not manu or manu.upper() == "UNKNOWN" else manu
    topo = (ins.get("answers") or {}).get("topology")
    run_cap = (ins.get("numeric") or {}).get("run_cap_measured_uf")
    topo_note = None
    if topo in ("cap_start", "split_phase") and run_cap:
        topo_note = (f"recorded {topo!r} but a run capacitor of {run_cap:g} µF was measured: UNVERIFIED (D-230)")
    keys = ("p_rated_kw", "v_rated_v", "i_rated_a", "speed_rpm", "f_rated_hz", "insulation_class",
            "run_cap_uf_nameplate", "duty", "ip_rating")
    nameplate = {k: npl.get(k) for k in keys if npl.get(k) not in (None, "", 0, 0.0)}
    missing = {"serial": "not recorded", "model": "not recorded"}
    if manu is None:
        missing["manufacturer"] = "nameplate unreadable / not recorded"
    return {"manufacturer": manu, "model": None, "serial": None, "nameplate": nameplate,
            "configuration": {"phases": 1, "topology": None if topo_note else topo, "topology_note": topo_note,
                              "mounting_feet": (ins.get("answers") or {}).get("mounting_feet")},
            "missing": missing, "source_folder": folder.name}


def session_from_folder(folder: Path, purpose: str = "post-rewind acceptance (uncoupled)",
                        station: str = STATION_2026_10, meter_id: str = METER_2026_10, mounting: str = "bolted",
                        vib_position: str = "DE pad", workshop: str = WORKSHOP, notes: list | None = None) -> dict:
    m = folder.name
    feats = A.motor_features(m)
    rr = _j(folder / "raw_resistance.json")
    temps = [v for v in (rr.get("temps_at_entry_c") or {}).values() if v is not None]
    pi = _j(folder / "pi_test.json")
    issues = ["single cold-R reading, two-wire", "within-session repeatability only"]
    if m == "24102026#3":
        issues.append("three-legged frame (expert note): vibration level depends on mounting")
    return C.session_record(
        session_id=f"S-{m}@{workshop}", date=f"{m[4:8]}-{m[2:4]}-{m[0:2]}", workshop=workshop, purpose=purpose,
        conditions={"coupling": "uncoupled", "station": station, "mounting": mounting, "vib_position": vib_position,
                    "mains_v": feats["mains_v"]["value"], "meter_id": meter_id,
                    "calibration": A.calibration(A.day_of(m))["file"], "run_length_s": 240,
                    "winding_temp_c": max(temps) if temps else None,
                    "winding_temp_note": "housing probes at the R reading (proxy for winding temperature)",
                    "ir_test_v": pi.get("test_voltage_v")},
        features=feats, quality={"issues": issues},
        notes=notes if notes is not None else
        [{"type": "repair", "text": "rewound at this workshop", "source": f"session record {m}"}])


def card_from_folder(folder: Path, motor_id: str | None = None) -> dict:
    c = C.new_card(identity_from_folder(folder), WORKSHOP, motor_id)
    return C.append_session(c, session_from_folder(folder))
