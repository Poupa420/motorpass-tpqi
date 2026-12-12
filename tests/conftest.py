import pytest

"""Test-session defaults (D-121): Qt offscreen + matplotlib Agg, as R11
requires on the command line, so a bare pytest run needs no X server."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MPLBACKEND", "Agg")


@pytest.fixture
def smoke_module():
    """scripts/hardware_smoke_test.py as a module (registered for dataclasses)."""
    import importlib.util
    import sys
    from pathlib import Path
    if "hardware_smoke_test" not in sys.modules:
        p = Path(__file__).resolve().parents[1] / "scripts" / "hardware_smoke_test.py"
        spec = importlib.util.spec_from_file_location("hardware_smoke_test", p)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["hardware_smoke_test"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["hardware_smoke_test"]


@pytest.fixture(autouse=True)
def _no_blocking_text_prompt(monkeypatch):
    """D-188: the protocol skip-reason prompt (QInputDialog.getText) is a real
    modal dialog; headless tests must never block on it. Default = operator
    cancelled (no reason ⇒ no skip). Tests that need a reason patch it."""
    try:
        from PyQt6.QtWidgets import QInputDialog
    except ImportError:
        return
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("", False)))


@pytest.fixture(autouse=True)
def _no_blocking_item_prompt(monkeypatch):
    """D-190: the 'which winding?' QInputDialog.getItem must not block headless tests."""
    try:
        from PyQt6.QtWidgets import QInputDialog
    except ImportError:
        return
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(lambda *a, **k: ("unknown", True)))
