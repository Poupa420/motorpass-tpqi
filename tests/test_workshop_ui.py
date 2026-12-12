"""D-234: MotorPass Workshop helpers + page walk (offscreen, no hardware)."""
import os
from datetime import datetime, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.config import KKTC_TZ  # noqa: E402
from app.workshop.main import instrument_status, newest_session, simple_tiles  # noqa: E402


def test_tiles_never_invent_values():
    t = dict((a, b) for a, b, _ in simple_tiles({"features": {"ir_1min_mohm": {"value": 2.0},
                                                              "i_over_in": {"value": None}}}))
    assert "BELOW" in t["Insulation (1 min)"]
    assert t["No-load current / nameplate"] == "not measured"
    assert t["Vibration (acceleration)"] == "not measured"


def test_newest_session_only_after_launch(tmp_path):
    for n in ("01012027#1", "01012027#2"):
        (tmp_path / n).mkdir()
        (tmp_path / n / "session_log.txt").write_text("x")
    assert newest_session(tmp_path, datetime.now(KKTC_TZ) + timedelta(hours=1)) is None
    assert newest_session(tmp_path, datetime.now(KKTC_TZ) - timedelta(hours=1)) is not None


def test_instrument_status_reports_missing_port(tmp_path):
    rows = instrument_status({"mega_port": "/dev/nope0", "pzem_port": "/dev/nope1"}, tmp_path)
    assert [ok for ok, *_ in rows] == [False, False, True]
    assert "Plug in" in rows[0][2]


def test_page_walk(tmp_path):
    from PyQt6.QtWidgets import QApplication

    from app.workshop.main import Workshop
    from tpqi_cards import card as C
    app = QApplication.instance() or QApplication([])
    w = Workshop(tmp_path, tmp_path / "cards")
    c = C.new_card({"manufacturer": "X", "nameplate": {"p_rated_kw": 1.1}}, "W")
    w.store.save(c)
    w.go("home")
    assert w.motor_list.count() == 1
    w.go("type")
    w.id_edit.setText(c["motor_id"][:-1] + ("0" if c["motor_id"][-1] != "0" else "1"))
    w._typed()
    assert "✖" in w.id_msg.text()
    w.set_card(c)
    for k in ("motor", "check", "choose", "results", "compare", "report", "done"):
        w.go(k)
    assert "1 of 9" not in w.step_lbl.text()
    app.processEvents()
