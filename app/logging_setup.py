"""File logging + global crash logger.

Two log files under `<base_dir>/logs/`:

    app.log     — INFO+ from every module of the app.  Rotates at 5 MB.
    crash.log   — every uncaught exception, with full traceback and timestamp.

Call `install(base_dir)` once at startup (main.py).  It's idempotent.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import KKTC_TZ

_INSTALLED = False


class _KktcFormatter(logging.Formatter):
    """D-175: log stamps in KKTC like every data file. The PC runs on EDT
    (UTC−4), so logs and data were 7 h apart."""
    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created, KKTC_TZ).strftime(datefmt or "%Y-%m-%d %H:%M:%S")


def install(base_dir: Path) -> Path:
    """Set up file logging + crash hook. Returns the log directory."""
    global _INSTALLED
    log_dir = Path(base_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    if _INSTALLED:
        return log_dir

    # ---- shared formatter
    fmt = _KktcFormatter(
        "%(asctime)s [%(levelname)-5s] %(name)-25s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S")
    fmt_central = _KktcFormatter(
        "%(asctime)s [%(levelname)-8s] %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S")

    # ---- app.log (rotating 5 MB × 3)
    app_handler = logging.handlers.RotatingFileHandler(
        log_dir / "app.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    app_handler.setFormatter(fmt)
    app_handler.setLevel(logging.INFO)

    # ---- central.log — single file covering app events, firmware events,
    #      serial I/O, relay commands, and rejection stats from all sources.
    #      Rotates at 20 MB so long sessions don't overflow.
    central_handler = logging.handlers.RotatingFileHandler(
        log_dir / "central.log", maxBytes=20_000_000, backupCount=5, encoding="utf-8")
    central_handler.setFormatter(fmt_central)
    central_handler.setLevel(logging.DEBUG)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(fmt)
    console_handler.setLevel(logging.INFO)

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    # Avoid duplicating handlers on reload
    for h in list(root.handlers):
        root.removeHandler(h)
    root.addHandler(app_handler)
    root.addHandler(central_handler)
    root.addHandler(console_handler)

    # Quiet down PyQt / matplotlib chatter
    for noisy in ("PyQt6", "matplotlib", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    # ---- crash.log via sys.excepthook
    crash_log = log_dir / "crash.log"

    def crash_hook(exc_type, exc_val, exc_tb):
        try:
            ts = datetime.now(KKTC_TZ).isoformat(timespec="seconds")
            body = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
            with open(crash_log, "a", encoding="utf-8") as f:
                f.write(f"\n{'='*72}\n[{ts}]  UNCAUGHT EXCEPTION\n{'='*72}\n{body}\n")
        except Exception:
            pass
        # Also log via the standard logger so it appears in app.log
        logging.getLogger("tpqi.crash").exception(
            "Uncaught exception", exc_info=(exc_type, exc_val, exc_tb))
        # Chain to the default handler so the console still shows it too
        sys.__excepthook__(exc_type, exc_val, exc_tb)

    sys.excepthook = crash_hook

    # ---- Qt exception hook: Qt swallows exceptions raised in slots by default
    # (which is exactly how the "silent exit" bug hid itself). Route them here.
    try:
        from PyQt6.QtCore import QtMsgType, qInstallMessageHandler
        def qt_msg_hook(mode, ctx, msg):
            level = {
                QtMsgType.QtDebugMsg:    logging.DEBUG,
                QtMsgType.QtInfoMsg:     logging.INFO,
                QtMsgType.QtWarningMsg:  logging.WARNING,
                QtMsgType.QtCriticalMsg: logging.ERROR,
                QtMsgType.QtFatalMsg:    logging.CRITICAL,
            }.get(mode, logging.INFO)
            logging.getLogger("tpqi.qt").log(level, msg)
        qInstallMessageHandler(qt_msg_hook)
    except Exception:
        pass

    logging.getLogger("tpqi").info(
        f"Logging installed  ·  app.log + crash.log in {log_dir}")

    # ---- Audit trail: NTP sync status at session start.
    # If a reviewer challenges the timestamps, this line proves the OS clock
    # was NTP-synced when the session began (per deviation D-16).
    try:
        ntp = _probe_ntp_status()
        logging.getLogger("tpqi.time").info(
            f"NTP: synced={ntp.get('synced')}  drift={ntp.get('drift_ms')}  "
            f"last_sync={ntp.get('last_sync')}  source={ntp.get('source')}")
        # Persist a per-session snapshot alongside the logs
        import json
        (log_dir / "ntp_status.json").write_text(
            json.dumps(ntp, indent=2), encoding="utf-8")
    except Exception as e:
        logging.getLogger("tpqi.time").warning(f"NTP probe failed: {e}")

    _INSTALLED = True
    return log_dir


def _probe_ntp_status() -> dict:
    """Return {synced, drift_ms, last_sync, source} using whatever the OS gives us.
    Falls back to a best-effort 'unknown' record if nothing is available."""
    import re
    import shutil
    import subprocess
    from datetime import datetime

    from .config import KKTC_TZ

    result: dict[str, Any] = {
        "probed_at": datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
        "synced":    None,
        "drift_ms":  None,
        "last_sync": None,
        "source":    "unknown",
        "raw":       "",
    }

    # ---- Try chronyc first (chronyd is what most modern Linux uses)
    if shutil.which("chronyc"):
        try:
            out = subprocess.check_output(
                ["chronyc", "tracking"], text=True, timeout=3)
            result["raw"] = out
            result["source"] = "chronyd"
            m = re.search(r"Leap status\s*:\s*(\S.*)", out)
            if m: result["synced"] = "Normal" in m.group(1)
            m = re.search(r"System time\s*:\s*([-\d.]+)\s*seconds", out)
            if m: result["drift_ms"] = round(abs(float(m.group(1))) * 1000, 2)
            m = re.search(r"Last offset\s*:\s*([-\d.]+)", out)
            if m and result["drift_ms"] is None:
                result["drift_ms"] = round(abs(float(m.group(1))) * 1000, 2)
            m = re.search(r"Ref time \(UTC\)\s*:\s*(.+)", out)
            if m: result["last_sync"] = m.group(1).strip()
            return result
        except Exception:
            pass

    # ---- Fallback: systemd-timesyncd via timedatectl
    if shutil.which("timedatectl"):
        try:
            out = subprocess.check_output(
                ["timedatectl", "status"], text=True, timeout=3)
            result["raw"] = out
            result["source"] = "systemd-timesyncd"
            m = re.search(r"System clock synchronized:\s*(\S+)", out)
            if m: result["synced"] = m.group(1).lower() == "yes"
            m = re.search(r"NTP service:\s*(\S+)", out)
            if m: result["source"] = f"NTP={m.group(1)}"
            return result
        except Exception:
            pass

    return result
