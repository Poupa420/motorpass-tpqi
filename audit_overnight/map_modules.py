"""Overnight audit Step 1: module dependency graph + risk ranking.

Reads graphify-out/graph.json (AST graph: imports/imports_from/calls edges)
and audit_overnight/coverage_before.json (pytest --cov --cov-branch).
Writes audit_overnight/MODULE_MAP.md.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
g = json.loads((ROOT / "graphify-out/graph.json").read_text())
cov = json.loads((ROOT / "audit_overnight/coverage_before.json").read_text())["files"]

node_file = {n["id"]: n.get("source_file", "") for n in g["nodes"]}
mods = sorted({f for f in node_file.values() if f.endswith(".py") and f.startswith(("app/", "scripts/"))})
imports, calls_in = defaultdict(set), defaultdict(int)
for e in g["links"]:
    a, b = node_file.get(e["source"], ""), node_file.get(e["target"], "")
    if a in mods and b in mods and a != b:
        if e["relation"] in ("imports", "imports_from"):
            imports[a].add(b)
        elif e["relation"] in ("calls", "indirect_call"):
            calls_in[b] += 1
importers = defaultdict(set)
for a, bs in imports.items():
    for b in bs:
        importers[b].add(a)

# Category weights (the overnight brief's order). Higher = reviewed first.
CAT = {
    "serial/data-in": (10, ["app/serial_io.py", "app/validator.py", "app/raw_logger.py", "app/relay_control.py"]),
    "capture/saved-outputs": (9, ["app/ui/test_screen.py", "app/main.py", "app/storage.py", "app/state_machine.py",
                                  "app/session_cache.py", "app/partial_test.py", "app/abort_reconstruction.py"]),
    "calibration/audit (new)": (9, ["app/corrections.py", "app/calibration.py", "app/ui/calibration_dialog.py",
                                    "scripts/session_audit.py", "scripts/hardware_smoke_test.py"]),
    "equations/scoring": (8, ["app/tpqi.py", "app/power_analysis.py", "app/uncertainty.py", "app/heating_reference.py",
                              "app/thermal_dynamics.py", "app/thermal_correction.py", "app/thermal_gate.py",
                              "app/thermal_attribution.py", "app/thermal_probes.py", "app/noload_sweep.py",
                              "app/sub_b_efficiency.py", "app/pump_condition.py", "app/pi_test.py",
                              "app/cycling_test.py", "app/installation_test.py", "app/vibration_metrics.py",
                              "app/fft_vibration.py", "app/burst_analysis.py", "app/motor_class_lookups.py",
                              "app/residential_impact.py", "app/sub_study_d.py"]),
    "verdicts/reports": (6, ["app/diagnostics.py", "app/bayes_diagnostics.py", "app/cross_validation.py",
                             "app/data_integrity.py", "app/historical_replay.py", "app/certification_gate.py",
                             "app/equation_register.py", "app/equation_summary_page.py", "app/methodology.py",
                             "app/inspection.py", "app/inspection_crosscheck.py", "app/ml_readiness.py",
                             "scripts/d114_time_consistent_replay.py", "scripts/mark_aliased_vibration.py"]),
}
cat_of = {m: (c, w) for c, (w, ms) in CAT.items() for m in ms}
rows = []
for m in mods:
    c, w = cat_of.get(m, ("UI/other", 2))
    loc = sum(1 for _ in (ROOT / m).open(encoding="utf-8"))
    cv = cov.get(m, {}).get("summary", {})
    br = cv.get("percent_covered", 0.0)
    risk = w * 10 + min(len(importers[m]), 10) * 2 + min(loc // 200, 10) + (100 - br) / 10
    rows.append((risk, m, c, loc, len(importers[m]), calls_in[m], br))
rows.sort(reverse=True)

out = ["# Module map + risk ranking (overnight audit Step 1)", "",
       "Source: graphify AST graph (`graphify update . --no-cluster`, 2,996 nodes / 6,970 edges) + "
       "pytest branch coverage. Risk = category weight×10 + importers×2 (≤10) + size (≤10) + uncovered/10.", "",
       "| rank | module | category | LOC | imported by | inbound calls | branch-cov % | risk |",
       "|---:|---|---|---:|---:|---:|---:|---:|"]
out += [f"| {i} | `{m}` | {c} | {loc} | {imp} | {ci} | {br:.0f} | {r:.0f} |"
        for i, (r, m, c, loc, imp, ci, br) in enumerate(rows, 1)]
out += ["", "## Import edges (module → modules it imports)", ""]
out += [f"- `{a}` → " + ", ".join(f"`{b}`" for b in sorted(bs)) for a, bs in sorted(imports.items())]
(ROOT / "audit_overnight/MODULE_MAP.md").write_text("\n".join(out) + "\n", encoding="utf-8")
print("\n".join(out[:42]))
