"""MotorPass Workshop: the operator front door (D-234).

Nine plain-language steps for a technician who is not comfortable with computers:
identify motor → (scan or type ID) → check instruments → choose test → run it in the existing
TPQI test program → simple results → comparison with the motor's own record → report → card update.

The measurement itself is done by the existing, validated test program (`app.main`): this screen
never measures anything and never invents a value. Results come from the session files it writes.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QProcess, Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QFont, QImage
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.brand import HEX, PRODUCT, SOFTWARE, VERDICT_COLOUR
from app.config import DEFAULT_DATA_DIR, IR_MIN_MOHM, KKTC_TZ

STEPS = ["Identify motor", "Scan or type ID", "Check instruments", "Choose test", "Run test",
         "Results", "Compare", "Report", "Update card"]
DEFAULT_SETTINGS = {"workshop": "HASTEKNIK-KKTC", "station": "MP-B1 #001", "meter_id": "PZEM-004T v3, USB (D-156 unit)",
                    "mounting": "bolted", "vib_position": "DE pad", "mega_port": "/dev/ttyUSB0",
                    "pzem_port": "/dev/ttyUSB1"}
PLAIN = {  # verdict -> one sentence for the main screen (no diagnosis words)
    "CONSISTENT": "Same as this motor's earlier record, within measurement uncertainty.",
    "CHANGED": "Some readings are measurably different from this motor's earlier record. See the technical view.",
    "NOT COMPARABLE": "Test conditions were different from last time, so the readings cannot be compared.",
    "INSUFFICIENT DATA": "Not enough earlier data to compare. This test becomes the motor's reference.",
}


def qss() -> str:
    h = HEX
    return f"""
    QWidget {{ background: {h['signal_white']}; color: {h['jet_black']}; font-size: 17px; }}
    QLabel#title {{ font-size: 30px; font-weight: bold; color: {h['anthracite']}; }}
    QLabel#hint {{ font-size: 17px; color: #4A5055; }}
    QFrame#header {{ background: {h['anthracite']}; border-bottom: 5px solid {h['signal_yellow']}; }}
    QFrame#header QLabel {{ background: transparent; color: white; font-size: 18px; }}
    QPushButton {{ background: {h['light_grey']}; border: 2px solid #8E9295; border-radius: 6px;
                  padding: 14px 22px; font-size: 20px; font-weight: bold; min-height: 44px; }}
    QPushButton:focus {{ border: 3px solid {h['signal_yellow']}; }}
    QPushButton#primary {{ background: {h['traffic_green']}; color: white; border-color: #00663F; }}
    QPushButton#back {{ background: white; font-weight: normal; }}
    QLineEdit {{ font-size: 28px; padding: 10px; border: 2px solid #8E9295; border-radius: 6px; background: white;
                font-family: 'DejaVu Sans Mono'; }}
    QListWidget, QTableWidget, QPlainTextEdit {{ background: white; font-size: 17px; }}
    """


def big_button(text: str, primary: bool = False) -> QPushButton:
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    return b


def tile(title: str, value: str, colour: str) -> QFrame:
    f = QFrame()
    f.setStyleSheet(f"QFrame {{ background: white; border: 3px solid {colour}; border-radius: 8px; }}"
                    "QLabel { border: none; background: transparent; }")
    v = QVBoxLayout(f)
    t = QLabel(title)
    t.setStyleSheet("font-size: 16px; color: #4A5055;")
    x = QLabel(value)
    x.setWordWrap(True)
    x.setStyleSheet(f"font-size: 24px; font-weight: bold; color: {colour if colour != HEX['signal_yellow'] else '#7A5200'};")
    v.addWidget(t)
    v.addWidget(x)
    return f


class Page(QWidget):
    def __init__(self, title: str, hint: str = ""):
        super().__init__()
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(36, 24, 36, 24)
        self.v.setSpacing(14)
        t = QLabel(title)
        t.setObjectName("title")
        self.v.addWidget(t)
        self.hint = QLabel(hint)
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        self.v.addWidget(self.hint)


class Workshop(QMainWindow):
    def __init__(self, data_dir: Path, cards_dir: Path):
        super().__init__()
        from tpqi_cards.store import CardStore

        self.data_dir = Path(data_dir)
        self.store = CardStore(cards_dir)
        sp = self.store.dir / "workshop.json"
        self.settings = {**DEFAULT_SETTINGS, **(json.loads(sp.read_text()) if sp.exists() else {})}
        self.card: dict | None = None
        self.proc: QProcess | None = None
        self.launch_time: datetime | None = None
        self.last_report: Path | None = None
        self.setWindowTitle(SOFTWARE)
        self.resize(1180, 800)
        root = QWidget()
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QFrame()
        head.setObjectName("header")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(24, 12, 24, 12)
        name = QLabel(f"<b>{PRODUCT}</b>  Workshop")
        name.setStyleSheet("font-size: 24px;")
        self.step_lbl = QLabel("")
        self.motor_lbl = QLabel("No motor selected")
        hl.addWidget(name)
        hl.addStretch(1)
        hl.addWidget(self.motor_lbl)
        hl.addSpacing(30)
        hl.addWidget(self.step_lbl)
        lay.addWidget(head)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self.pages: dict[str, tuple[int, int]] = {}
        for key, step, build in (("home", 1, self._home), ("scan", 2, self._scan), ("type", 2, self._type),
                                 ("new", 1, self._new), ("motor", 1, self._motor), ("check", 3, self._check),
                                 ("choose", 4, self._choose), ("run", 5, self._run), ("results", 6, self._results),
                                 ("compare", 7, self._compare), ("report", 8, self._report), ("done", 9, self._done)):
            w = build()
            self.pages[key] = (self.stack.addWidget(w), step)
        self.go("home")

    # ------------------------------------------------------------------ navigation
    def go(self, key: str) -> None:
        idx, step = self.pages[key]
        self.stack.setCurrentIndex(idx)
        self.step_lbl.setText(f"Step {step} of 9 · {STEPS[step - 1]}")
        refresh = getattr(self, f"_refresh_{key}", None)
        if refresh:
            refresh()

    def nav(self, page: Page, back: str | None, *buttons: QPushButton) -> None:
        row = QHBoxLayout()
        if back:
            b = big_button("◀  Back")
            b.setObjectName("back")
            b.clicked.connect(lambda: self.go(back))
            row.addWidget(b)
        row.addStretch(1)
        for x in buttons:
            row.addWidget(x)
        page.v.addStretch(1)
        page.v.addLayout(row)

    def set_card(self, card: dict) -> None:
        self.card = card
        i = card["identity"]
        n = i.get("nameplate") or {}
        self.motor_lbl.setText(f"{card['motor_id']}  ·  {i.get('manufacturer') or 'make not recorded'} "
                               f"{n.get('p_rated_kw', '?')} kW")

    def error(self, title: str, what: str, todo: str) -> None:
        QMessageBox.warning(self, title, f"{what}\n\nWhat to do: {todo}")

    def open_motor(self, motor_id: str) -> None:
        from tpqi_cards import card as C

        if not self.store.exists(motor_id):
            r = QMessageBox.question(self, "Motor not found",
                                     f"Motor {motor_id} is not on this computer yet.\n\n"
                                     "Does the owner have its card on a USB stick? Press Yes to import it.\n"
                                     "Press No to go back.")
            if r == QMessageBox.StandardButton.Yes:
                self.import_card()
            return
        card = self.store.load(motor_id)
        problems = C.verify(card)
        if problems:
            QMessageBox.information(self, "Card check", "\n".join(problems))
        self.set_card(card)
        self.go("motor")

    def import_card(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "Choose the motor card on the USB stick", str(Path.home()),
                                           "MotorPass card (*.tpqi.json *.tpqi.zip *.json *.zip)")
        if not f:
            return
        r = self.store.import_file(Path(f))
        QMessageBox.information(self, f"Import: {r.status}", r.message + ("\n\n" + "\n".join(r.findings)
                                                                          if r.findings else ""))
        if r.motor_id and r.status in ("NEW", "UPDATED", "UNCHANGED"):
            self.open_motor(r.motor_id)

    # ------------------------------------------------------------------ 1 home
    def _home(self) -> Page:
        p = Page("Which motor is on the station?", "Scan the sticker on the motor, type its ID, or register a new motor.")
        g = QGridLayout()
        for k, (txt, slot, prim) in enumerate((("📷  Scan motor sticker", lambda: self.go("scan"), True),
                                               ("⌨  Type motor ID", lambda: self.go("type"), False),
                                               ("＋  New motor (no sticker)", lambda: self.go("new"), False),
                                               ("💾  Import card from USB", self.import_card, False))):
            b = big_button(txt, prim)
            b.setMinimumHeight(90)
            b.clicked.connect(slot)
            g.addWidget(b, k // 2, k % 2)
        p.v.addLayout(g)
        p.v.addWidget(QLabel("Motors on this computer (double-click to open):"))
        self.motor_list = QListWidget()
        self.motor_list.itemDoubleClicked.connect(lambda it: self.open_motor(it.data(Qt.ItemDataRole.UserRole)))
        p.v.addWidget(self.motor_list, 1)
        return p

    def _refresh_home(self) -> None:
        self.motor_list.clear()
        for r in self.store.search():
            it = QListWidgetItem(f"{r['motor_id']}    {r['manufacturer'] or 'make not recorded'}    "
                                 f"{r['p_rated_kw'] or '?'} kW    {r['sessions']} test(s), last {r['last_date'] or '—'}")
            it.setData(Qt.ItemDataRole.UserRole, r["motor_id"])
            self.motor_list.addItem(it)

    # ------------------------------------------------------------------ 2 scan / type
    def _scan(self) -> Page:
        p = Page("Hold the sticker in front of the camera", "Keep it still, about 20 cm away. "
                 "If the camera does not find it in 10 seconds, press 'Type ID instead'.")
        self.scan_status = QLabel("Starting camera…")
        self.scan_status.setStyleSheet("font-size: 22px;")
        self.cam_view = QLabel()
        self.cam_view.setMinimumSize(640, 400)
        self.cam_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cam_view.setStyleSheet("background: #222; color: white;")
        p.v.addWidget(self.cam_view, 1)
        p.v.addWidget(self.scan_status)
        t = big_button("⌨  Type ID instead")
        t.clicked.connect(lambda: self._leave_scan("type"))
        back = big_button("◀  Back")
        back.setObjectName("back")
        back.clicked.connect(lambda: self._leave_scan("home"))
        row = QHBoxLayout()
        row.addWidget(back)
        row.addStretch(1)
        row.addWidget(t)
        p.v.addLayout(row)
        self.camera: Any = None
        return p

    def _leave_scan(self, key: str) -> None:
        self._stop_camera()
        self.go(key)

    def _refresh_scan(self) -> None:
        try:
            from PyQt6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaDevices, QVideoSink
        except ImportError:
            self.scan_status.setText("Camera support is not installed. Type the ID instead.")
            return
        devs = QMediaDevices.videoInputs()
        if not devs:
            self.scan_status.setText("No camera found. Type the ID instead.")
            return
        cam = QCamera(devs[0])
        self.camera = cam
        self.capture = QMediaCaptureSession()
        self.sink = QVideoSink()
        self.capture.setCamera(cam)
        self.capture.setVideoSink(self.sink)
        self._frame = 0
        self.sink.videoFrameChanged.connect(self._on_frame)
        cam.start()
        self.scan_status.setText("Looking for a MotorPass sticker…")

    def _on_frame(self, frame) -> None:
        img = frame.toImage()
        if img.isNull():
            return
        from PyQt6.QtGui import QPixmap
        self.cam_view.setPixmap(QPixmap.fromImage(img).scaled(self.cam_view.size(), Qt.AspectRatioMode.KeepAspectRatio))
        self._frame += 1
        if self._frame % 6:
            return
        from tpqi_cards import qr
        for text in qr.decode(qimage_to_pil(img)):
            try:
                mid = qr.id_from_text(text)
            except ValueError:
                self.scan_status.setText("A code was found but it is not a MotorPass sticker.")
                continue
            self._stop_camera()
            self.open_motor(mid)
            return

    def _stop_camera(self) -> None:
        cam = getattr(self, "camera", None)
        if cam is not None:
            cam.stop()
            self.camera = None

    def _type(self) -> Page:
        p = Page("Type the motor ID", "It is printed under the QR code, for example TPQI-7K3M9-QX2HD-8. "
                 "Capital or small letters both work. The letter O and the number 0 are treated the same.")
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText("TPQI-_____-_____-_")
        self.id_msg = QLabel("")
        self.id_msg.setWordWrap(True)
        self.id_msg.setStyleSheet("font-size: 20px;")
        p.v.addWidget(self.id_edit)
        p.v.addWidget(self.id_msg)
        ok = big_button("Open motor  ▶", True)
        ok.clicked.connect(self._typed)
        self.id_edit.returnPressed.connect(self._typed)
        self.nav(p, "home", ok)
        return p

    def _typed(self) -> None:
        from tpqi_cards import ids

        try:
            mid = ids.parse(self.id_edit.text())
        except ValueError as e:
            self.id_msg.setText(f"<span style='color:{HEX['signal_red']}'>✖ {e}</span>")
            return
        self.id_msg.setText("")
        self.open_motor(mid)

    # ------------------------------------------------------------------ 1b new motor
    def _new(self) -> Page:
        p = Page("Register a new motor", "Copy what is on the nameplate. Leave a box empty if you cannot read it: "
                 "empty is better than a guess. A new permanent ID and a sticker are made for you.")
        form = QFormLayout()
        self.new_fields = {}
        for key, label in (("manufacturer", "Manufacturer"), ("model", "Model"), ("serial", "Serial number"),
                           ("p_rated_kw", "Power (kW)"), ("v_rated_v", "Voltage (V)"), ("i_rated_a", "Current (A)"),
                           ("speed_rpm", "Speed (rpm)"), ("run_cap_uf_nameplate", "Run capacitor (µF)")):
            e = QLineEdit()
            e.setStyleSheet("font-size: 20px; font-family: 'DejaVu Sans';")
            self.new_fields[key] = e
            form.addRow(QLabel(label), e)
        p.v.addLayout(form)
        ok = big_button("Create card and sticker  ▶", True)
        ok.clicked.connect(self._create)
        self.nav(p, "home", ok)
        return p

    def _create(self) -> None:
        from tpqi_cards import card as C
        from tpqi_cards import qr

        vals = {k: e.text().strip() for k, e in self.new_fields.items()}
        npl = {}
        for k in ("p_rated_kw", "v_rated_v", "i_rated_a", "speed_rpm", "run_cap_uf_nameplate"):
            if vals[k]:
                try:
                    npl[k] = float(vals[k].replace(",", "."))
                except ValueError:
                    self.error("Number not understood", f"'{vals[k]}' is not a number.", "Type only digits, e.g. 1.5")
                    return
        ident = {"manufacturer": vals["manufacturer"] or None, "model": vals["model"] or None,
                 "serial": vals["serial"] or None, "nameplate": npl, "configuration": {"phases": 1},
                 "missing": {k: "not on nameplate / not readable" for k in ("manufacturer", "model", "serial")
                             if not vals[k]}}
        card = C.new_card(ident, self.settings["workshop"])
        self.store.save(card)
        out = qr.sticker_png(card, self.store.dir / "stickers" / f"{card['motor_id']}_sticker.png")
        self.set_card(card)
        QMessageBox.information(self, "Motor registered",
                                f"New motor ID: {card['motor_id']}\n\nThe sticker is saved at:\n{out}\n\n"
                                "Print it, cover it with clear tape and fix it to the terminal-box lid or a foot.")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(out)))
        self.go("motor")

    # ------------------------------------------------------------------ motor overview
    def _motor(self) -> Page:
        p = Page("Motor", "")
        self.motor_info = QLabel()
        self.motor_info.setWordWrap(True)
        self.motor_info.setTextFormat(Qt.TextFormat.RichText)
        p.v.addWidget(self.motor_info)
        test = big_button("▶  Test this motor", True)
        test.clicked.connect(lambda: self.go("check"))
        rep = big_button("📄  Report")
        rep.clicked.connect(lambda: self.go("report"))
        exp = big_button("💾  Copy card to USB")
        exp.clicked.connect(self.export_card)
        stk = big_button("🏷  Sticker")
        stk.clicked.connect(self.show_sticker)
        self.nav(p, "home", stk, exp, rep, test)
        return p

    def _refresh_motor(self) -> None:
        c = self.card
        if not c:
            return
        i, n = c["identity"], c["identity"].get("nameplate") or {}
        last = c["sessions"][-1] if c["sessions"] else None
        topo = (i.get("configuration") or {}).get("topology_note")
        self.motor_info.setText(
            f"<p style='font-size:34px; font-family:DejaVu Sans Mono'><b>{c['motor_id']}</b></p>"
            f"<p style='font-size:22px'>{i.get('manufacturer') or 'Make not recorded'} · {n.get('p_rated_kw', '?')} kW · "
            f"{n.get('v_rated_v', '?')} V · nameplate current {n.get('i_rated_a', '?')} A</p>"
            f"<p>Tests on record: <b>{len(c['sessions'])}</b>"
            f"{' · last on ' + last['date'] + ' at ' + last['workshop'] if last else ''}</p>"
            f"<p>Reference record: <b>{c['baseline']['status']}</b></p>"
            + (f"<p style='color:{HEX['signal_blue']}'>Note: {topo}</p>" if topo else ""))

    def show_sticker(self) -> None:
        from tpqi_cards import qr

        assert self.card is not None
        out = qr.sticker_png(self.card, self.store.dir / "stickers" / f"{self.card['motor_id']}_sticker.png")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(out)))

    def export_card(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose the USB stick (or a folder)", str(Path.home()))
        if not d:
            return
        assert self.card is not None
        extras = [self.last_report] if self.last_report and self.last_report.exists() else None
        out = self.store.export(self.card["motor_id"], Path(d), extras)
        QMessageBox.information(self, "Card copied", f"The motor card was copied to:\n{out}\n\n"
                                "Give it to the motor owner. Any MotorPass workshop can read it, without internet.")

    # ------------------------------------------------------------------ 3 instruments
    def _check(self) -> Page:
        p = Page("Check the instruments", "Every line must be green before the test. Red lines say what to do.")
        self.check_box = QVBoxLayout()
        p.v.addLayout(self.check_box)
        self.check_log = QPlainTextEdit()
        self.check_log.setReadOnly(True)
        self.check_log.setMaximumHeight(170)
        p.v.addWidget(self.check_log)
        again = big_button("↻  Check again")
        again.clicked.connect(self._refresh_check)
        full = big_button("Full rig check (2 min)")
        full.clicked.connect(self._full_check)
        nxt = big_button("Continue  ▶", True)
        nxt.clicked.connect(lambda: self.go("choose"))
        self.nav(p, "motor", again, full, nxt)
        return p

    def _refresh_check(self) -> None:
        while self.check_box.count():
            item = self.check_box.takeAt(0)
            w = item.widget() if item else None
            if w:
                w.deleteLater()
        for ok, text, todo in instrument_status(self.settings, self.data_dir):
            lab = QLabel(f"{'✔' if ok else '✖'}  {text}" + ("" if ok else f"<br>&nbsp;&nbsp;&nbsp;→ {todo}"))
            lab.setStyleSheet(f"font-size: 20px; color: {HEX['traffic_green'] if ok else HEX['signal_red']};")
            self.check_box.addWidget(lab)

    def _full_check(self) -> None:
        script = Path(__file__).resolve().parents[2] / "scripts" / "hardware_smoke_test.py"
        self.check_log.setPlainText("Running the full rig check. The motor socket will click on and off. "
                                    "Keep hands away from the motor.\n")
        pr = QProcess(self)
        pr.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        pr.readyRead.connect(lambda: self.check_log.appendPlainText(bytes(pr.readAll().data()).decode(errors="replace")))
        pr.finished.connect(lambda code, _s: self.check_log.appendPlainText(
            "\nRESULT: rig check PASSED" if code == 0 else "\nRESULT: rig check FAILED. Read the lines above; "
            "do not test a motor until it passes."))
        pr.start(sys.executable, [str(script), "--port", self.settings["mega_port"], "--pzem-port",
                                  self.settings["pzem_port"], "--toggle-ssr", "--check-watchdog"])
        self._check_proc = pr

    # ------------------------------------------------------------------ 4 choose test
    def _choose(self) -> Page:
        p = Page("Choose the test", "Both tests run with the motor UNCOUPLED (nothing on the shaft). "
                 "Never set the variac above the mains voltage.")
        self.test_choice = "standard"
        std = big_button("Standard test\nResistance, insulation, no-load run, repeat runs  ·  about 20 min", True)
        var = big_button("Standard test + voltage steps\nAlso 4 variac steps down from mains  ·  about 25 min")
        for b, k in ((std, "standard"), (var, "variac")):
            b.setMinimumHeight(110)
            b.clicked.connect(lambda _=False, k=k: self._start(k))
            p.v.addWidget(b)
        old = big_button("Use a test that is already recorded")
        old.clicked.connect(self._pick_recorded)
        p.v.addWidget(old)
        self.nav(p, "check")
        return p

    def _start(self, kind: str) -> None:
        self.test_choice = kind
        self.launch_time = datetime.now(KKTC_TZ)
        self.run_log.setPlainText(
            "The TPQI test program is opening in a new window.\n\n"
            "1. Follow its steps one by one.\n"
            + ("2. At the voltage-step stage, turn the variac DOWN in 4 steps from the mains voltage, "
               "20 seconds each. Stop at once if the current starts to rise.\n" if kind == "variac" else "")
            + "When it says the test is finished, close that window. This screen continues by itself.")
        self.go("run")
        self.proc = QProcess(self)
        self.proc.finished.connect(lambda *_: self._after_test())
        self.proc.start(sys.executable, ["-m", "app.main", "--port", self.settings["mega_port"], "--pzem-port",
                                         self.settings["pzem_port"], "--data-dir", str(self.data_dir)])

    def _pick_recorded(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose the recorded test folder (DDMMYYYY#N)",
                                             str(self.data_dir / "data"))
        if d:
            self._link(Path(d))

    # ------------------------------------------------------------------ 5 run
    def _run(self) -> Page:
        p = Page("Test running", "")
        self.run_log = QPlainTextEdit()
        self.run_log.setReadOnly(True)
        self.run_log.setStyleSheet("font-size: 22px;")
        p.v.addWidget(self.run_log, 1)
        done = big_button("The test window is closed  ▶", True)
        done.clicked.connect(self._after_test)
        self.nav(p, None, done)
        return p

    def _after_test(self) -> None:
        assert self.card is not None
        if self.stack.currentIndex() != self.pages["run"][0]:
            return
        new = newest_session(self.data_dir / "data", self.launch_time)
        if new is None:
            self.error("No new test found", "No test folder was written after the test program opened.",
                       "If the test was stopped early, start it again. Already-recorded data is never deleted.")
            self.go("choose")
            return
        r = QMessageBox.question(self, "Confirm the motor",
                                 f"The test was saved as {new.name}.\n\nWas this motor {self.card['motor_id']}?")
        if r == QMessageBox.StandardButton.Yes:
            self._link(new)

    def _link(self, folder: Path) -> None:
        from tpqi_cards import card as C
        from tpqi_cards.from_session import session_from_folder

        assert self.card is not None
        if any(s["session_id"].startswith(f"S-{folder.name}@") for s in self.card["sessions"]):
            QMessageBox.information(self, "Already on the card", f"Test {folder.name} is already on this card.")
            self.go("results")
            return
        try:
            s = session_from_folder(folder, purpose="workshop test", station=self.settings["station"],
                                    meter_id=self.settings["meter_id"], mounting=self.settings["mounting"],
                                    vib_position=self.settings["vib_position"], workshop=self.settings["workshop"],
                                    notes=[])
        except Exception as e:  # noqa: BLE001 — any read failure must reach the operator in plain words
            self.error("Could not read this test", f"The measurements of {folder.name} could not be read ({e}).",
                       "The recorded data is safe and unchanged. Ask the engineer to look at it.")
            return
        card = C.append_session(self.card, s)
        self.store.save(card)
        self.set_card(card)
        self.go("results")

    # ------------------------------------------------------------------ 6 results
    def _results(self) -> Page:
        p = Page("Results", "Simple view. Press 'Technical view' for every number with its uncertainty and method.")
        self.tiles = QGridLayout()
        p.v.addLayout(self.tiles)
        self.tech = QTableWidget()
        self.tech.setVisible(False)
        p.v.addWidget(self.tech, 1)
        t = big_button("Technical view")
        t.clicked.connect(lambda: self.tech.setVisible(not self.tech.isVisible()))
        nxt = big_button("Compare with earlier record  ▶", True)
        nxt.clicked.connect(lambda: self.go("compare"))
        self.nav(p, "motor", t, nxt)
        return p

    def _refresh_results(self) -> None:
        while self.tiles.count():
            item = self.tiles.takeAt(0)
            w = item.widget() if item else None
            if w:
                w.deleteLater()
        if not self.card or not self.card["sessions"]:
            return
        s = self.card["sessions"][-1]
        for k, (title, value, col) in enumerate(simple_tiles(s)):
            self.tiles.addWidget(tile(title, value, col), k // 3, k % 3)
        f = s["features"]
        self.tech.setColumnCount(5)
        self.tech.setHorizontalHeaderLabels(["Quantity", "Value", "± (k=1)", "Unit", "Method / note"])
        self.tech.setRowCount(len(f))
        from tpqi_cards.compare import LABEL
        for r, (k, x) in enumerate(f.items()):
            val, u = x.get("value"), x.get("u")
            for c, v in enumerate((LABEL.get(k, k), None if val is None else f"{val:.4g}",
                                   None if u is None else f"{u:.2g}", x.get("unit"),
                                   x.get("method", "") + ("; " + x["note"] if x.get("note") else ""))):
                self.tech.setItem(r, c, QTableWidgetItem("not measured" if v is None and c == 1 else
                                                         "" if v is None else str(v)))
        self.tech.resizeColumnsToContents()

    # ------------------------------------------------------------------ 7 compare
    def _compare(self) -> Page:
        p = Page("Compared with this motor's earlier record", "Only this motor's own history is used. "
                 "A difference is not a fault diagnosis.")
        self.cmp_banner = QLabel()
        self.cmp_banner.setWordWrap(True)
        p.v.addWidget(self.cmp_banner)
        self.cmp_table = QTableWidget()
        p.v.addWidget(self.cmp_table, 1)
        nxt = big_button("Make report  ▶", True)
        nxt.clicked.connect(lambda: self.go("report"))
        self.nav(p, "results", nxt)
        return p

    def _refresh_compare(self) -> None:
        s = self.card["sessions"][-1] if self.card and self.card["sessions"] else None
        cmp_ = (s or {}).get("comparison")
        verdict = cmp_["overall"] if cmp_ else "INSUFFICIENT DATA"
        col = VERDICT_COLOUR.get(verdict, "#6E7378")
        self.cmp_banner.setText(f"<div style='font-size:28px; color:{col if verdict != 'CHANGED' else '#7A5200'}'>"
                                f"<b>{verdict}</b></div><div style='font-size:20px'>{PLAIN[verdict]}</div>")
        rows = (cmp_ or {}).get("features", [])
        self.cmp_table.setVisible(bool(rows))
        self.cmp_table.setColumnCount(5)
        self.cmp_table.setHorizontalHeaderLabels(["Quantity", "Earlier", "Now", "Verdict", "Why"])
        self.cmp_table.setRowCount(len(rows))
        for r, x in enumerate(rows):
            for c, v in enumerate((x["label"], x.get("baseline"), x.get("new"), x["verdict"], x.get("reason", ""))):
                it = QTableWidgetItem("—" if v is None else (f"{v:.4g} {x['unit']}" if isinstance(v, float) else str(v)))
                if c == 3:
                    it.setForeground(Qt.GlobalColor.white)
                    it.setBackground(QImage_colour(VERDICT_COLOUR.get(v, "#6E7378")))
                self.cmp_table.setItem(r, c, it)
        self.cmp_table.resizeColumnsToContents()

    # ------------------------------------------------------------------ 8 report
    def _report(self) -> Page:
        p = Page("Engineering report", "The report is a PDF with the measured values, graphs, data quality, "
                 "the comparison and its limitations. It is made on this computer; no internet is used.")
        self.rep_msg = QLabel("")
        self.rep_msg.setWordWrap(True)
        self.rep_msg.setStyleSheet("font-size: 20px;")
        p.v.addWidget(self.rep_msg)
        mk = big_button("📄  Make the PDF report", True)
        mk.clicked.connect(self._make_report)
        nxt = big_button("Update card  ▶")
        nxt.clicked.connect(lambda: self.go("done"))
        self.nav(p, "motor", mk, nxt)
        return p

    def _make_report(self) -> None:
        from tpqi_reports import motor_report

        if not self.card or not self.card["sessions"]:
            self.error("No test yet", "This motor has no test on its card.", "Test the motor first.")
            return
        m = self.card["sessions"][-1]["session_id"][2:].split("@")[0]
        self.rep_msg.setText("Making the report… (about 20 seconds)")
        QApplication.processEvents()
        try:
            self.last_report = motor_report(m, self.store.dir / "reports", self.card)
        except Exception as e:  # noqa: BLE001
            self.error("Report not made", f"The report could not be made ({e}).", "The data is safe. Ask the engineer.")
            return
        self.rep_msg.setText(f"Report saved: {self.last_report}")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.last_report)))

    # ------------------------------------------------------------------ 9 done
    def _done(self) -> Page:
        p = Page("Motor card updated", "")
        self.done_msg = QLabel()
        self.done_msg.setWordWrap(True)
        self.done_msg.setStyleSheet("font-size: 21px;")
        p.v.addWidget(self.done_msg)
        exp = big_button("💾  Copy card to the owner's USB", True)
        exp.clicked.connect(self.export_card)
        home = big_button("Next motor")
        home.clicked.connect(lambda: self.go("home"))
        self.nav(p, None, home, exp)
        return p

    def _refresh_done(self) -> None:
        from tpqi_cards import card as C

        c = self.card
        if not c:
            return
        ok = not C.verify(c)
        self.done_msg.setText(f"Card {c['motor_id']} now holds {len(c['sessions'])} test(s) (revision "
                              f"{c['card_revision']}). Integrity check: {'OK' if ok else 'PROBLEM, see card check'}.\n\n"
                              "The card is saved on this computer. Copy it to the owner's USB stick so the motor's "
                              "history travels with it.")


# ---------------------------------------------------------------------- helpers (testable without a screen)
def QImage_colour(hexcol: str):
    from PyQt6.QtGui import QColor
    return QColor(hexcol)


def qimage_to_pil(img: QImage):
    from PIL import Image

    img = img.convertToFormat(QImage.Format.Format_RGB888)
    ptr: Any = img.constBits()
    ptr.setsize(img.sizeInBytes())
    return Image.frombuffer("RGB", (img.width(), img.height()), ptr.asstring(), "raw", "RGB", img.bytesPerLine(), 1)


def instrument_status(settings: dict, data_dir: Path) -> list[tuple[bool, str, str]]:
    out = []
    try:
        from serial.tools import list_ports
        present = {p.device for p in list_ports.comports()}
    except Exception:  # noqa: BLE001
        present = set()
    for key, name in (("mega_port", "Measurement board (Arduino)"), ("pzem_port", "Power meter (PZEM)")):
        dev = settings[key]
        ok = dev in present or Path(dev).exists()
        out.append((ok, f"{name} on {dev}", "Plug in its USB cable. If it is plugged in, unplug it, wait 5 s, "
                    "plug it in again, then press 'Check again'."))
    try:
        (data_dir / "data").mkdir(parents=True, exist_ok=True)
        probe = data_dir / "data" / ".write_test"
        probe.write_text("ok")
        probe.unlink()
        out.append((True, f"Data folder can be written ({data_dir})", ""))
    except OSError:
        out.append((False, f"Data folder cannot be written ({data_dir})", "Free some disk space or ask the engineer."))
    return out


def newest_session(data_root: Path, after: datetime | None) -> Path | None:
    best = None
    for f in data_root.glob("*#*"):
        log = f / "session_log.txt"
        if not log.exists():
            continue
        t = datetime.fromtimestamp(log.stat().st_mtime, KKTC_TZ)
        if (after is None or t >= after) and (best is None or t > best[0]):
            best = (t, f)
    return best[1] if best else None


def simple_tiles(s: dict) -> list[tuple[str, str, str]]:
    """Plain-language result tiles. Only measured values; nothing is classified without a standard."""
    f = s["features"]
    g, grey = HEX["traffic_green"], "#6E7378"
    tiles = []
    ir = (f.get("ir_1min_mohm") or {}).get("value")
    tiles.append(("Insulation (1 min)", "not measured" if ir is None else
                  (f"{ir:g} MΩ · PASS" if ir >= IR_MIN_MOHM else f"{ir:g} MΩ · BELOW {IR_MIN_MOHM:g} MΩ"),
                  grey if ir is None else (g if ir >= IR_MIN_MOHM else HEX["signal_red"])))
    io = (f.get("i_over_in") or {}).get("value")
    tiles.append(("No-load current / nameplate", "not measured" if io is None else f"{100 * io:.0f} %",
                  grey if io is None else (g if io <= 1 else HEX["signal_red"])))
    p = (f.get("p_in_w") or {}).get("value")
    tiles.append(("Power taken with no load", "not measured" if p is None else f"{p:.0f} W", HEX["signal_blue"]))
    v = (f.get("vib_rms_mg") or {}).get("value")
    tiles.append(("Vibration (acceleration)", "not measured" if v is None else f"{v:.0f} mg", HEX["signal_blue"]))
    r = (f.get("r_cold_ohm") or {}).get("value")
    tiles.append(("Winding resistance", "not measured" if r is None else f"{r:g} Ω", HEX["signal_blue"]))
    c = (f.get("run_cap_uf") or {}).get("value")
    tiles.append(("Run capacitor", "not measured" if c is None else f"{c:g} µF", HEX["signal_blue"]))
    return tiles


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="motorpass")
    ap.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    ap.add_argument("--cards", type=Path, default=None, help="card folder (default <data-dir>/cards)")
    a = ap.parse_args(argv)
    app = QApplication(sys.argv[:1])
    app.setFont(QFont("DejaVu Sans", 13))
    app.setStyleSheet(qss())
    w = Workshop(a.data_dir, a.cards or a.data_dir / "cards")
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
