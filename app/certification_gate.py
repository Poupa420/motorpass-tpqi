"""D-70 (Session 3, G-11 + G-12) — certification-gate policy helpers.

Two policies live here so the UI-side certification button (planned for
Session 4) has one place to consult:

  G-11: HIGH-CONFIDENCE DIAGNOSTIC REQUIRES HAND-CHECK GROUND TRUTH.
        If the diagnostic engine's top-1 or top-2 hypothesis carries a
        confidence >= DIAGNOSTICS_ALERT_THRESHOLD_PCT (60), the operator
        must have recorded the hand-check observations that would confirm
        or refute the finding — otherwise the verdict is machine-only and
        should not be written to summary.json as a final classification.

  G-12: ADVISORY MUST BE ACKNOWLEDGED BEFORE ENDORSEMENT.
        If TpqiResult.advisories has any amber-or-red item, the
        endorsement certificate cannot be printed until the operator has
        explicitly acknowledged each advisory (persisted per-motor).

Both are pure data policies — no PyQt6 dependency. UI just calls
`ok, blockers = evaluate_certification(...)` and gates the print button
on the returned list.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CertificationVerdict:
    ok: bool
    blockers: list          # human-readable strings
    unresolved_advisories: list   # sub_score names of unresolved advisories
    hand_check_gap: list          # missing observations (radial_play etc.)

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "blockers": list(self.blockers),
            "unresolved_advisories": list(self.unresolved_advisories),
            "hand_check_gap": list(self.hand_check_gap),
        }


def evaluate_certification(
    tpqi_dict: dict | None,
    diagnostics_dict: dict | None,
    mechanical_observations: dict | None,
    acknowledged_advisories: list[str] | None = None,
) -> CertificationVerdict:
    """Return whether it's OK to print an endorsement certificate.

    Inputs are plain dicts matching what's stored in summary.json blocks;
    None where not captured.

    - tpqi_dict: TpqiResult.as_dict() shape (may contain 'advisories' list).
    - diagnostics_dict: DiagnosticsResult.as_dict() shape (contains 'ranked').
    - mechanical_observations: {'hand_spin', 'bearing_sound', 'radial_play',
                                 'axial_play', 'switch_caps_freshly_serviced'}
    - acknowledged_advisories: list of sub_score names the operator has ticked.

    G-11 rule: if any top-2 diagnostic hypothesis has confidence >= 60
    AND the hand-check observations relevant to it are 'not_checked',
    block certification with a "hand-check missing" blocker.

    G-12 rule: any advisory NOT in acknowledged_advisories → blocker.
    """
    from .config import DIAGNOSTICS_ALERT_THRESHOLD_PCT
    blockers: list[str] = []
    unresolved: list[str] = []
    hand_check_gap: list[str] = []
    ack = set(acknowledged_advisories or [])

    # ── G-12: advisories acknowledged? ─────────────────────────────────
    for adv in (tpqi_dict or {}).get("advisories") or []:
        name = adv.get("sub_score")
        if name and name not in ack:
            unresolved.append(name)
            blockers.append(
                f"Advisory on {name} (level={adv.get('level')}) not "
                f"acknowledged — {adv.get('recommended_check', '')}"
            )

    # ── G-11: hand-check required when top-2 diag ≥ 60 % ───────────────
    mo = mechanical_observations or {}
    ranked = (diagnostics_dict or {}).get("ranked") or []
    for h in ranked[:2]:
        if h.get("confidence", 0) < DIAGNOSTICS_ALERT_THRESHOLD_PCT:
            continue
        fid = h.get("fault_id", "")
        # Fault families and their relevant hand-checks (D-39 map).
        if fid in ("worn_bearings", "air_gap_eccentricity", "rotor_imbalance"):
            if mo.get("hand_spin", "not_checked") == "not_checked":
                hand_check_gap.append("hand_spin")
            if mo.get("bearing_sound", "not_checked") == "not_checked":
                hand_check_gap.append("bearing_sound")
            if fid in ("worn_bearings", "air_gap_eccentricity"):
                if mo.get("radial_play", "not_checked") == "not_checked":
                    hand_check_gap.append("radial_play")
        if fid == "stuck_centrifugal_switch":
            if mo.get("switch_caps_freshly_serviced", "not_checked") == "not_checked":
                hand_check_gap.append("switch_caps_freshly_serviced")

    if hand_check_gap:
        missing = ", ".join(sorted(set(hand_check_gap)))
        blockers.append(
            f"High-confidence diagnostic requires operator hand-check "
            f"ground truth: {missing}"
        )

    return CertificationVerdict(
        ok=not blockers,
        blockers=blockers,
        unresolved_advisories=unresolved,
        hand_check_gap=sorted(set(hand_check_gap)),
    )
