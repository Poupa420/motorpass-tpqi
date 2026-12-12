"""Resume-path hydration tests (D-41 audit-fix #5).

When a motor is re-opened, TestScreen._replay_from_folder() rebuilds
`ctx.cycling_result` and `ctx.installation_result` from the stored JSON
files. Previously this used SimpleNamespace which silently drops fields
that were renamed. D-41 fix uses the real CyclingResult / InstallationResult
constructors so a field rename raises TypeError immediately.

These tests exercise the same constructor-based hydration in isolation
(no Qt / no filesystem) so a rename regression fires here without needing
to spin up the full GUI.
"""
import pytest

from app.cycling_test import CyclingResult
from app.installation_test import InstallationResult, InstallationRun


class TestCyclingHydration:
    def test_hydrates_from_dict_with_all_fields(self):
        """Simulate exactly what test_screen.py:_replay_from_folder does."""
        d = {
            "starting_pf_drift_pct": 1.2,
            "inrush_drift_pct": 3.4,
            "steady_i_drift_pct": 0.8,
            "max_drift_pct": 3.4,
            "verdict": "CONSISTENT",
            "plain_note": "healthy",
            "dated": "2026-08-05T00:00:00+03:00",
        }
        r = CyclingResult(
            cycles=[],
            starting_pf_drift_pct=float(d.get("starting_pf_drift_pct", 0.0)),
            inrush_drift_pct=float(d.get("inrush_drift_pct", 0.0)),
            steady_i_drift_pct=float(d.get("steady_i_drift_pct", 0.0)),
            max_drift_pct=float(d.get("max_drift_pct", 0.0)),
            verdict=d.get("verdict", ""),
            plain_note=d.get("plain_note", ""),
            dated=d.get("dated", ""),
        )
        assert r.max_drift_pct == 3.4
        assert r.verdict == "CONSISTENT"
        # Round-trip through as_dict — proves the JSON→dataclass→JSON path
        assert r.as_dict()["max_drift_pct"] == 3.4

    def test_constructor_rejects_unknown_kwarg(self):
        """D-41 audit-fix #5 core guard: if someone types a typo like
        `max_drift_pcnt` (missing 'e'), TypeError fires at load time
        instead of silently landing on a SimpleNamespace attribute."""
        with pytest.raises(TypeError):
            CyclingResult(
                cycles=[],
                starting_pf_drift_pct=0.0,
                inrush_drift_pct=0.0,
                steady_i_drift_pct=0.0,
                max_drift_pcnt=1.0,   # ← typo
                verdict="", plain_note="", dated="",
            )


class TestInstallationHydration:
    def test_hydrates_nested_runs(self):
        run_json = {
            "condition": "anchored",
            "vib_rms_mm_s": 1.2, "mic_level_adc": 300.0,
            "duration_s": 30.0, "n_samples": 150, "housing_c_end": 45.0,
        }
        d = {
            "anchored": run_json,
            "unanchored": {**run_json, "condition": "unanchored",
                             "vib_rms_mm_s": 2.4, "mic_level_adc": 900.0},
            "vib_ratio": 2.0, "sound_ratio": 3.0, "max_ratio": 3.0,
            "verdict": "SENSITIVE", "plain_note": "",
            "dated": "2026-08-05T00:00:00+03:00",
        }
        _mk = lambda k: InstallationRun(
            condition=d[k]["condition"],
            vib_rms_mm_s=float(d[k]["vib_rms_mm_s"]),
            mic_level_adc=float(d[k]["mic_level_adc"]),
            duration_s=float(d[k]["duration_s"]),
            n_samples=int(d[k]["n_samples"]),
            housing_c_end=float(d[k]["housing_c_end"]),
        )
        r = InstallationResult(
            anchored=_mk("anchored"), unanchored=_mk("unanchored"),
            vib_ratio=d["vib_ratio"], sound_ratio=d["sound_ratio"],
            max_ratio=d["max_ratio"], verdict=d["verdict"],
            plain_note=d["plain_note"], dated=d["dated"],
        )
        assert r.max_ratio == 3.0
        assert r.unanchored.vib_rms_mm_s == 2.4
