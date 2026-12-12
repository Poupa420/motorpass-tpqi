# PyInstaller spec — one-click .exe (COWORK §14 step 12).
#
# Build with:      pyinstaller build_exe.spec
# Output:          dist/TPQI_Station.exe   (single ~40 MB file)

# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

a = Analysis(
    ["app/main.py"],
    pathex=["."],
    binaries=[],
    datas=[
        ("docs/OPERATOR_MANUAL.md",   "docs"),
        ("docs/WIRING_GUIDE.html",    "docs"),
        ("docs/ARDUINO_SETUP.md",     "docs"),
        ("docs/USB_POWER_BUDGET.md",  "docs"),
    ],
    hiddenimports=[
        "PyQt6.sip",
        "pyqtgraph",
        "matplotlib.backends.backend_qtagg",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="TPQI_Station",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # windowed application, no console popup
    icon=None,
)
