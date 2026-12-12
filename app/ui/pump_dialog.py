"""D-80 + PART O — Pump Test manual dialog.

Four operator-typed numbers plus a pump identifier and optional
nameplate shutoff head. Persists to `pump_condition.json` in the
motor folder. All computation is delegated to
`app.pump_condition.compute_pump_condition`.

No flow meter, no wet path in this dialog — the operator uses the
workshop pressure gauge and clamp meter and types the four numbers.
Decimal separators normalised from `2,2` → 2.2 via
`app.pump_condition.parse_decimal`.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QTextEdit,
    QVBoxLayout,
)

from ..pump_condition import PumpTestInput, compute_pump_condition, parse_decimal


class PumpTestDialog(QDialog):
    """Modal dialog collecting the 4 measurements + pump ID."""

    def __init__(self, motor_dir: Path, parent=None,
                  nameplate_shutoff_head_m: Optional[float] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Pump Test — manual entry (no flow meter, D-95)")
        self.setModal(True)
        self.resize(560, 540)
        self._motor_dir = Path(motor_dir)
        self._nameplate_shutoff = nameplate_shutoff_head_m

        outer = QVBoxLayout(self)
        outer.addWidget(QLabel(
            "<b>Pump Test — operator entry.</b><br>"
            "Read the workshop pressure gauge (bar) and clamp meter (A) at "
            "each valve position. Type both values. Decimal comma or dot "
            "accepted. Flow is not measured on this rig — hydraulic power "
            "and pump efficiency are therefore not computed."))

        # Identifier
        idbox = QGroupBox("Pump identifier")
        idform = QFormLayout(idbox)
        self._e_pump_id = QLineEdit()
        self._e_pump_id.setPlaceholderText("workshop tag or serial")
        idform.addRow("Pump ID", self._e_pump_id)
        self._e_nameplate_head = QLineEdit()
        if nameplate_shutoff_head_m is not None:
            self._e_nameplate_head.setText(f"{nameplate_shutoff_head_m:.2f}")
        self._e_nameplate_head.setPlaceholderText(
            "optional — needed for the wear-ratio verdict")
        idform.addRow("Nameplate shutoff head (m)", self._e_nameplate_head)
        outer.addWidget(idbox)

        # Valve fully closed
        closed_box = QGroupBox("Valve fully CLOSED")
        cform = QFormLayout(closed_box)
        self._e_p_closed = QLineEdit()
        self._e_i_closed = QLineEdit()
        self._e_p_closed.setPlaceholderText("bar")
        self._e_i_closed.setPlaceholderText("A (clamp)")
        cform.addRow("Pressure (bar)", self._e_p_closed)
        cform.addRow("Current (A)",    self._e_i_closed)
        outer.addWidget(closed_box)

        # Valve fully open
        open_box = QGroupBox("Valve fully OPEN")
        oform = QFormLayout(open_box)
        self._e_p_open = QLineEdit()
        self._e_i_open = QLineEdit()
        self._e_p_open.setPlaceholderText("bar")
        self._e_i_open.setPlaceholderText("A (clamp)")
        oform.addRow("Pressure (bar)", self._e_p_open)
        oform.addRow("Current (A)",    self._e_i_open)
        outer.addWidget(open_box)

        # Result view
        self._result_view = QTextEdit()
        self._result_view.setReadOnly(True)
        self._result_view.setPlaceholderText(
            "Result will appear after you click Compute + save.")
        outer.addWidget(self._result_view, 1)

        # Status + buttons
        self._status = QLabel("")
        self._status.setStyleSheet("color: #b71c1c;")
        outer.addWidget(self._status)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save |
            QDialogButtonBox.StandardButton.Cancel)
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setText("Compute + save")
        buttons.accepted.connect(self._try_save)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self.result_path: Optional[Path] = None

    def _try_save(self) -> None:
        pump_id = self._e_pump_id.text().strip()
        if not pump_id:
            self._status.setText("Pump ID is required.")
            return
        try:
            p_cl = parse_decimal(self._e_p_closed.text())
            i_cl = parse_decimal(self._e_i_closed.text())
            p_op = parse_decimal(self._e_p_open.text())
            i_op = parse_decimal(self._e_i_open.text())
        except ValueError as e:
            self._status.setText(f"Numeric parse error: {e}")
            return
        namehead_str = self._e_nameplate_head.text().strip()
        namehead: Optional[float] = None
        if namehead_str:
            try:
                namehead = parse_decimal(namehead_str)
            except ValueError as e:
                self._status.setText(f"Nameplate head parse error: {e}")
                return
        try:
            inp = PumpTestInput(
                pump_id=pump_id,
                pressure_closed_bar=p_cl, current_closed_a=i_cl,
                pressure_open_bar=p_op,   current_open_a=i_op,
                nameplate_shutoff_head_m=namehead,
            )
            result = compute_pump_condition(inp)
        except ValueError as e:
            self._status.setText(str(e))
            return
        self.result_path = self._motor_dir / "pump_condition.json"
        self.result_path.write_text(json.dumps(result.as_dict(), indent=2))
        self._result_view.setPlainText(
            f"Shutoff head:     {result.shutoff_head_m:.2f} m "
            f"({inp.pressure_closed_bar:.2f} bar)\n"
            f"Wear ratio:       {result.shutoff_head_ratio}\n"
            f"Verdict:          {result.shutoff_verdict}\n\n"
            f"Current delta:    {result.current_delta_a:+.2f} A "
            f"({result.current_delta_pct:+.1f} %)\n"
            f"Load direction:   {result.load_direction}\n"
            f"  {result.load_direction_note}\n\n"
            f"Hydraulic power / efficiency: NOT COMPUTED\n"
            f"  {result.no_flow_available_note}\n\n"
            f"Written: {self.result_path}"
        )
        self._status.setText("")
        # Switch Save → Close after successful write.
        buttons: QDialogButtonBox = self.findChild(QDialogButtonBox)  # type: ignore[assignment]
        if buttons is not None:
            buttons.setStandardButtons(QDialogButtonBox.StandardButton.Close)
            buttons.rejected.connect(self.accept)
