"""Nameplate form (COWORK §6).

- Every numeric field has an NA toggle.
- Sanity bounds — out-of-range values pop a "double-check" confirm.
- Auto-computes R_nominal from caliper wire gauge (allow override).
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QDoubleValidator, QFont
from PyQt6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import session_cache
from ..config import NAMEPLATE_BOUNDS
from ..storage import Nameplate, nameplate_num
from ..tpqi import (
    r_nominal_empirical,
    r_nominal_empirical_provenance,
    r_nominal_empirical_range,
)


def parse_number_or_range(text: str) -> tuple[float | None, float | None, float | None]:
    """Parse '0.90', '0.90-1.06', '0.90 - 1.06' into (mean, min, max).
    Returns (None, None, None) on empty or bad input. For a single number,
    min == max == mean. A range with min > max is auto-swapped."""
    t = (text or "").strip().replace(",", ".")
    if not t:
        return None, None, None
    if "-" in t:
        parts = [p.strip() for p in t.split("-", 1)]
        try:
            a = float(parts[0]); b = float(parts[1])
        except ValueError:
            return None, None, None
        lo, hi = (a, b) if a <= b else (b, a)
        return (lo + hi) / 2.0, lo, hi
    try:
        v = float(t)
        return v, v, v
    except ValueError:
        return None, None, None


class _NumField(QWidget):
    """LineEdit + NA checkbox — auto-disables input when NA.
    When allow_range=True the field also accepts '0.90-1.06' etc.; value()
    returns the mean, range() returns (min, max)."""
    def __init__(self, label: str, bounds: tuple[float, float] | None = None,
                 unit: str = "", parent=None, allow_range: bool = False):
        super().__init__(parent)
        self.label_text = label; self.bounds = bounds
        self.allow_range = allow_range
        h = QHBoxLayout(self); h.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel(label); lbl.setFixedWidth(220); lbl.setStyleSheet("color:#eee;")
        self.edit = QLineEdit(); self.edit.setStyleSheet(_INPUT_STYLE)
        if not allow_range:
            # D-52 (G-7): accept both '.' and ',' as decimal separator so
            # Turkish-locale operators can type 2,05 without the widget
            # blocking the keystroke. value()/parse_number_or_range already
            # normalise comma → dot for parsing.
            from PyQt6.QtCore import QLocale
            v = QDoubleValidator(); v.setLocale(QLocale(QLocale.Language.Turkish))
            self.edit.setValidator(v)
        if unit:
            unit_lbl = QLabel(unit); unit_lbl.setStyleSheet("color:#888;"); unit_lbl.setFixedWidth(40)
        else:
            unit_lbl = QLabel(""); unit_lbl.setFixedWidth(40)
        self.na = QCheckBox("NA"); self.na.setStyleSheet("color:#f0ad4e; padding:0 8px;")
        self.na.toggled.connect(self._on_na)
        h.addWidget(lbl); h.addWidget(self.edit, 1); h.addWidget(unit_lbl); h.addWidget(self.na)

    def _on_na(self, on: bool):
        self.edit.setDisabled(on)
        if on: self.edit.setText("")

    def value(self) -> float | None:
        if self.na.isChecked(): return None
        if self.allow_range:
            mean, _lo, _hi = parse_number_or_range(self.edit.text())
            return mean
        t = self.edit.text().strip().replace(",", ".")
        if not t: return None
        try: return float(t)
        except ValueError: return None

    def range(self) -> tuple[float | None, float | None]:
        """(min, max) if allow_range is set; (val, val) for a plain number;
        (None, None) otherwise."""
        if self.na.isChecked(): return None, None
        if self.allow_range:
            _mean, lo, hi = parse_number_or_range(self.edit.text())
            return lo, hi
        v = self.value()
        return (v, v) if v is not None else (None, None)

    def raw_text(self) -> str:
        return self.edit.text().strip()

    def is_na(self) -> bool: return self.na.isChecked()


class _TextField(QWidget):
    def __init__(self, label: str, required: bool = False, parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self); h.setContentsMargins(0, 0, 0, 0)
        lbl_txt = label + (" *" if required else "")
        lbl = QLabel(lbl_txt); lbl.setFixedWidth(220); lbl.setStyleSheet("color:#eee;")
        self.edit = QLineEdit(); self.edit.setStyleSheet(_INPUT_STYLE)
        self.na = QCheckBox("NA"); self.na.setStyleSheet("color:#f0ad4e; padding:0 8px;")
        self.na.toggled.connect(lambda on: self.edit.setDisabled(on))
        if required: self.na.setDisabled(True)
        h.addWidget(lbl); h.addWidget(self.edit, 1); h.addSpacing(40); h.addWidget(self.na)

    def value(self) -> str: return self.edit.text().strip()
    def is_na(self) -> bool: return self.na.isChecked()


class NameplateScreen(QWidget):
    """Emits `saved(Nameplate)` when the operator confirms."""
    saved = pyqtSignal(object)
    back_clicked = pyqtSignal()

    def __init__(self, has_pump: bool, base_dir: Path | None = None,
                 cache_key: str | None = None,
                 bearings_condition: str = "unknown", parent=None):
        super().__init__(parent)
        self.has_pump = has_pump
        self.bearings_condition = bearings_condition
        self.base_dir = base_dir
        self.cache_key = cache_key

        outer = QVBoxLayout(self); outer.setContentsMargins(40, 30, 40, 30)
        title = QLabel("Nameplate")
        f = QFont(); f.setPointSize(26); f.setBold(True); title.setFont(f)
        title.setStyleSheet("color:#eee;")
        outer.addWidget(title)

        sub = QLabel(
            "Copy from the motor's factory plate. Tick NA if a field is worn "
            "or missing — the software will flag it."
        )
        sub.setStyleSheet("color:#8fbcff; padding-bottom:12px;"); sub.setWordWrap(True)
        outer.addWidget(sub)

        # ---- fields
        b = NAMEPLATE_BOUNDS
        self.f_manuf = _TextField("Manufacturer / brand", required=True)
        self.f_p     = _NumField("Rated power (P)",   b["p_rated_kw"],       "kW")
        self.f_v     = _NumField("Rated voltage (V)", b["v_rated_v"],        "V")
        self.f_i     = _NumField("Full-load current (I_FL)", b["i_rated_a"], "A")
        self.f_n     = _NumField("Rated speed",       b["speed_rpm"],        "rpm")
        self.f_f     = _NumField("Frequency",          (49.0, 51.0),          "Hz")
        self.f_ins   = _TextField("Insulation class")
        self.f_pf    = _NumField("Nameplate PF",       (0.5, 1.0),            "")
        self.f_duty  = _TextField("Duty / IP")
        # D-195: one capacitor field — the START cap on a cap-start motor.
        self.f_cap      = _NumField("Capacitor (nameplate)", b["run_cap_uf"], "µF")
        self.f_cap_meas = _NumField("Capacitor (measured)",  b["run_cap_uf"], "µF")
        for cap_field in (self.f_cap, self.f_cap_meas):
            cap_field.setToolTip("Run cap on PSC / cap-run motors; START cap on cap-start motors.")
        # Wire gauge accepts a single value ('0.90') OR a range for motors with
        # two winding diameters ('0.90-1.06' or '0.90 - 1.06'). Range is
        # typical for capacitor-start / capacitor-run motors where main and
        # aux windings use different wire gauges. Mean is used for R_nominal;
        # both endpoints are persisted for defensibility.
        self.f_wire     = _NumField("Wire gauge (mm, or range 'min-max')",
                                      b["wire_gauge_mm"], "mm", allow_range=True)
        self.f_eff   = _NumField("Nameplate efficiency", b["eff_nameplate_pct"], "%")
        # R_nominal — comes from ONE of three sources, in order of preference:
        #   1) caliper on the actual rewind wire → physics formula (best; D-01)
        #   2) manufacturer datasheet / online public data for this exact model
        #   3) empirical from rated kW (falls back if wire is NA and no override)
        # The operator can type over the auto-computed value at any time; whatever
        # sits in the field on save wins.
        self.f_rnom  = _NumField("R_nominal (Ω, caliper / datasheet / auto)",
                                   (0.1, 200.0), "Ω")
        # Turn caliper into a live recompute of Rnom
        self.f_wire.edit.textChanged.connect(self._recompute_r_nominal)
        self.f_p.edit.textChanged.connect(self._recompute_r_nominal)

        grid = QGridLayout(); grid.setVerticalSpacing(8); grid.setHorizontalSpacing(24)
        fields = [self.f_manuf, self.f_p, self.f_v, self.f_i, self.f_n, self.f_f,
                  self.f_ins,  self.f_pf, self.f_duty, self.f_cap, self.f_cap_meas,
                  self.f_wire, self.f_eff,  self.f_rnom]
        for i, w in enumerate(fields):
            grid.addWidget(w, i // 2, i % 2)
        outer.addLayout(grid)

        # ---- summary
        pump_note = QLabel(
            f"Pump attached: {'YES' if has_pump else 'NO — pump test will be skipped'}")
        pump_note.setStyleSheet(
            f"color:{'#5cb85c' if has_pump else '#8fbcff'}; font-size:14px; padding:12px 0;")
        outer.addWidget(pump_note)

        # Fast-path checkbox — skips 15 min rest requirement if the motor came
        # off the shelf at ambient. See DEVIATIONS_LOG D-08 amendment.
        self._arrived_cold = QCheckBox(
            "Motor arrived cold from the shelf (skip 15 min rest requirement)")
        self._arrived_cold.setStyleSheet(
            "color:#8fbcff; font-size:14px; padding:6px 0;")
        outer.addWidget(self._arrived_cold)

        outer.addStretch(1)

        row = QHBoxLayout()
        back = QPushButton("Back"); back.setStyleSheet(_BTN_MUTED)
        save = QPushButton("Save & continue →"); save.setStyleSheet(_BTN_PRIMARY)
        save.setDefault(True); save.setAutoDefault(True)
        save.clicked.connect(self._save)
        back.setAutoDefault(False)
        back.clicked.connect(self.back_clicked.emit)
        row.addWidget(back); row.addStretch(1); row.addWidget(save)
        outer.addLayout(row)

        # Enter in any nameplate field submits the form.
        for fld in (self.f_manuf, self.f_p, self.f_v, self.f_i, self.f_n,
                     self.f_f, self.f_ins, self.f_pf, self.f_duty, self.f_cap,
                     self.f_cap_meas, self.f_wire, self.f_eff, self.f_rnom):
            if hasattr(fld, "edit"):
                fld.edit.returnPressed.connect(self._save)

        # ---- restore any cached draft
        self._restore_cache()
        # ---- autosave every keystroke / toggle
        for fld in (self.f_manuf, self.f_p, self.f_v, self.f_i, self.f_n,
                     self.f_f, self.f_ins, self.f_pf, self.f_duty, self.f_cap,
                     self.f_cap_meas, self.f_wire, self.f_eff, self.f_rnom):
            if hasattr(fld, "edit"):
                fld.edit.textChanged.connect(self._autosave)
            if hasattr(fld, "na"):
                fld.na.toggled.connect(self._autosave)
        self._arrived_cold.toggled.connect(self._autosave)

    def _cache_state(self) -> dict:
        return {
            "manuf": self.f_manuf.value(),
            "p": self.f_p.value(),   "p_na": self.f_p.is_na(),
            "v": self.f_v.value(),   "v_na": self.f_v.is_na(),
            "i": self.f_i.value(),   "i_na": self.f_i.is_na(),
            "n": self.f_n.value(),   "n_na": self.f_n.is_na(),
            "f": self.f_f.value(),   "f_na": self.f_f.is_na(),
            "ins": self.f_ins.value(),
            "pf": self.f_pf.value(), "pf_na": self.f_pf.is_na(),
            "duty": self.f_duty.value(),
            "cap": self.f_cap.value(),         "cap_na": self.f_cap.is_na(),
            "cap_meas": self.f_cap_meas.value(),"cap_meas_na": self.f_cap_meas.is_na(),
            "wire": self.f_wire.raw_text(),    "wire_na": self.f_wire.is_na(),
            "eff": self.f_eff.value(),         "eff_na": self.f_eff.is_na(),
            "rnom": self.f_rnom.value(),
            "arrived_cold": self._arrived_cold.isChecked(),
        }

    def _restore_cache(self):
        if not self.base_dir or not self.cache_key:
            return
        d = session_cache.load(self.base_dir, self.cache_key)
        if not d:
            return
        # populate every field that was cached
        def set(fld, key, na_key=None):
            v = d.get(key)
            if v is not None:
                fld.edit.setText(str(v))
            if na_key and d.get(na_key):
                fld.na.setChecked(True)
        self.f_manuf.edit.setText(d.get("manuf") or "")
        set(self.f_p,    "p",    "p_na")
        set(self.f_v,    "v",    "v_na")
        set(self.f_i,    "i",    "i_na")
        set(self.f_n,    "n",    "n_na")
        set(self.f_f,    "f",    "f_na")
        self.f_ins.edit.setText(d.get("ins") or "")
        set(self.f_pf,   "pf",   "pf_na")
        self.f_duty.edit.setText(d.get("duty") or "")
        set(self.f_cap,      "cap",      "cap_na")
        set(self.f_cap_meas, "cap_meas", "cap_meas_na")
        set(self.f_wire,     "wire",     "wire_na")
        set(self.f_eff,      "eff",      "eff_na")
        set(self.f_rnom,     "rnom")
        if d.get("arrived_cold"):
            self._arrived_cold.setChecked(True)

    def _autosave(self, *_):
        if self.base_dir and self.cache_key:
            try:
                session_cache.save(self.base_dir, self.cache_key, self._cache_state())
            except Exception:
                pass

    # ---- helpers
    def _recompute_r_nominal(self, *_):
        # Prefill R_nominal from the empirical(kW) formula whenever rated kW is
        # present — regardless of whether wire gauge is set. The operator can
        # ALWAYS type over it with a datasheet value or a physics-computed one.
        #
        # Placeholder shows the ±40 % single-point-fit uncertainty band
        # explicitly (per r_nominal_empirical_range, tpqi.py) so the operator
        # sees the estimate is a rough one, not authoritative.
        p = self.f_p.value()
        if p:
            try:
                r = r_nominal_empirical(p)
                lo, hi = r_nominal_empirical_range(p)
                src = r_nominal_empirical_provenance(p)
                self.f_rnom.edit.setPlaceholderText(
                    f"≈ {r:.2f} Ω  (band {lo:.2f}–{hi:.2f})  [{src}]")
                if not self.f_rnom.edit.text().strip():
                    self.f_rnom.edit.setText(f"{r:.2f}")
            except ValueError:
                pass

    def _check_bounds(self, field: _NumField, key: str) -> bool:
        if field.is_na(): return True
        v = field.value()
        if v is None:
            QMessageBox.warning(self, "Missing", f"{field.label_text} is empty."); return False
        lo, hi = NAMEPLATE_BOUNDS.get(key, (float("-inf"), float("inf")))
        if not (lo <= v <= hi):
            r = QMessageBox.question(
                self, "Double-check",
                f"{field.label_text} = {v} is outside expected {lo}–{hi}.\n"
                f"Confirm the value on the nameplate?")
            return r == QMessageBox.StandardButton.Yes
        return True

    def _save(self):
        if not self.f_manuf.value():
            QMessageBox.warning(self, "Missing", "Manufacturer is required."); return
        checks = [
            (self.f_p,    "p_rated_kw"),
            (self.f_v,    "v_rated_v"),
            (self.f_i,    "i_rated_a"),
            (self.f_n,    "speed_rpm"),
            (self.f_wire, "wire_gauge_mm"),
            (self.f_cap,  "run_cap_uf"),
            (self.f_eff,  "eff_nameplate_pct"),
        ]
        for fld, key in checks:
            if not self._check_bounds(fld, key): return
        na = {}
        for fld, key in checks + [(self.f_f, "f"), (self.f_pf, "pf"), (self.f_ins, "ins"),
                                    (self.f_duty, "duty")]:
            if fld.is_na(): na[key] = True

        try:
            np = Nameplate(
                manufacturer=self.f_manuf.value(),
                # D-168 (P4): blank / N/A → None, never 0.0 or 50 Hz
                p_rated_kw = nameplate_num(self.f_p.value()),
                v_rated_v  = nameplate_num(self.f_v.value()),
                i_rated_a  = nameplate_num(self.f_i.value()),
                speed_rpm  = nameplate_num(self.f_n.value()),
                f_rated_hz = nameplate_num(self.f_f.value()),
                insulation_class = self.f_ins.value(),
                pf_nameplate = nameplate_num(self.f_pf.value()),
                duty = self.f_duty.value(),
                ip_rating = "",
                run_cap_uf = nameplate_num(self.f_cap.value()),
                run_cap_uf_measured = nameplate_num(self.f_cap_meas.value()),
                wire_gauge_mm = nameplate_num(self.f_wire.value()),
                r_nominal_ohm = nameplate_num(self.f_rnom.value()),
                has_pump = self.has_pump,
                bearings_condition = self.bearings_condition,
                na_flags = na,
            )
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e)); return
        # Attach the fast-path flag as an extra attribute so main.py can propagate it
        setattr(np, "arrived_cold", self._arrived_cold.isChecked())
        # Preserve wire-gauge range endpoints + raw text for defensibility.
        # nameplate.json will include wire_gauge_mm (mean) plus wire_gauge_mm_min /
        # _max / _raw so a reviewer can see whether it was a single value or a
        # range across two winding diameters (e.g. main + aux).
        w_lo, w_hi = self.f_wire.range()
        setattr(np, "wire_gauge_mm_min", w_lo)
        setattr(np, "wire_gauge_mm_max", w_hi)
        setattr(np, "wire_gauge_mm_raw", self.f_wire.raw_text())
        # Committed — clear the draft (data is now in the motor folder)
        if self.base_dir and self.cache_key:
            session_cache.clear(self.base_dir, self.cache_key)
        self.saved.emit(np)


_INPUT_STYLE = (
    "QLineEdit { background:#111; color:#fff; padding:6px; border:1px solid #333;"
    "  border-radius:4px; font-size:14px;}"
    "QLineEdit:disabled { background:#080808; color:#444;}"
)
_BTN_PRIMARY = (
    "QPushButton { background:#5cb85c; color:#111; font-size:18px; font-weight:700;"
    "  border:none; border-radius:8px; padding:12px 24px;}"
)
_BTN_MUTED = (
    "QPushButton { background:#333; color:#eee; font-size:16px;"
    "  border:1px solid #555; border-radius:8px; padding:10px 20px;}"
)
