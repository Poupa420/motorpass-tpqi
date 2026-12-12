#!/usr/bin/env bash
# ENGI401 TPQI — Arduino setup automation.
#
#   bash arduino_setup.sh                # install everything, compile only
#   bash arduino_setup.sh --upload       # ...and upload to the detected Mega
#   bash arduino_setup.sh --monitor      # ...and stream serial after upload
#   bash arduino_setup.sh --scan         # upload an I²C address-scanner sketch
#
# Idempotent — safe to re-run.  Written for Linux (Debian/Ubuntu/Kali/Arch);
# works on macOS with brew for the arduino-cli install step; will exit
# cleanly on other platforms with a manual-install hint.

set -e

# ─── colours ──────────────────────────────────────────────────────────────
if [ -t 1 ]; then
  BOLD="\033[1m"; GRN="\033[32m"; YLW="\033[33m"; RED="\033[31m"; NC="\033[0m"
else
  BOLD=""; GRN=""; YLW=""; RED=""; NC=""
fi
say()  { echo -e "${BOLD}→${NC} $*"; }
ok()   { echo -e "  ${GRN}✓${NC} $*"; }
warn() { echo -e "  ${YLW}⚠${NC} $*"; }
die()  { echo -e "  ${RED}✗${NC} $*"; exit 1; }

# ─── arg parsing ──────────────────────────────────────────────────────────
DO_UPLOAD=0
DO_MONITOR=0
DO_SCAN=0
for arg in "$@"; do
  case "$arg" in
    --upload)  DO_UPLOAD=1  ;;
    --monitor) DO_UPLOAD=1; DO_MONITOR=1 ;;
    --scan)    DO_UPLOAD=1; DO_SCAN=1 ;;
    -h|--help) grep -E '^# ' "$0" | head -12 ; exit 0 ;;
    *) warn "unknown arg: $arg" ;;
  esac
done

cd "$(dirname "$0")"
HERE="$PWD"
# arduino-cli requires the sketch .ino to be in a folder of the same name.
# Accept EITHER layout: firmware/engi401_rig.ino OR firmware/engi401_rig/engi401_rig.ino
if [ -f "$HERE/engi401_rig/engi401_rig.ino" ]; then
  INO_FILE="$HERE/engi401_rig/engi401_rig.ino"
elif [ -f "$HERE/engi401_rig.ino" ]; then
  # Auto-fix layout so arduino-cli is happy — one-shot, idempotent.
  say "Reorganising sketch into 'engi401_rig/' so arduino-cli can compile it…"
  mkdir -p "$HERE/engi401_rig"
  mv "$HERE/engi401_rig.ino" "$HERE/engi401_rig/engi401_rig.ino"
  INO_FILE="$HERE/engi401_rig/engi401_rig.ino"
  ok "moved → $INO_FILE"
else
  die "engi401_rig.ino not found in $HERE or $HERE/engi401_rig/"
fi

# ─── 1. Ensure arduino-cli is present ─────────────────────────────────────
INSTALL_DIR="$HOME/.local/bin"
if ! command -v arduino-cli >/dev/null 2>&1; then
  say "Installing arduino-cli into $INSTALL_DIR …"
  mkdir -p "$INSTALL_DIR"
  case "$(uname)" in
    Linux|Darwin)
      if command -v curl >/dev/null 2>&1; then
        curl -fsSL https://raw.githubusercontent.com/arduino/arduino-cli/master/install.sh \
          | BINDIR="$INSTALL_DIR" sh
      elif command -v wget >/dev/null 2>&1; then
        wget -qO- https://raw.githubusercontent.com/arduino/arduino-cli/master/install.sh \
          | BINDIR="$INSTALL_DIR" sh
      else
        die "Need curl or wget to fetch arduino-cli.  Install one and retry."
      fi
      export PATH="$INSTALL_DIR:$PATH"
      ok "arduino-cli installed"
      warn "Add this to your ~/.zshrc or ~/.bashrc for future sessions:"
      warn "  export PATH=\"\$HOME/.local/bin:\$PATH\""
      ;;
    *)
      die "Unsupported OS: $(uname).  Install arduino-cli manually and re-run."
      ;;
  esac
else
  ok "arduino-cli already installed at $(command -v arduino-cli)"
fi

# ─── 2. Init config + update indexes ──────────────────────────────────────
say "Initialising config + refreshing indexes…"
arduino-cli config init --overwrite >/dev/null 2>&1 || true
arduino-cli core update-index 2>&1 | tail -1 || true
arduino-cli lib update-index  2>&1 | tail -1 || true
ok "indexes updated"

# ─── 3. Board support ─────────────────────────────────────────────────────
say "Installing Arduino AVR core (for the Mega 2560)…"
arduino-cli core install arduino:avr 2>&1 | tail -3 || true
ok "AVR core installed"

# ─── 4. Libraries ─────────────────────────────────────────────────────────
say "Installing firmware libraries…"
LIBS=(
  "MPU6050"                       # by Electronic Cats
  "PZEM004Tv30"                   # by Jakub Mandula — exact registry name
  "MAX6675 library"               # by Adafruit
  "DHT sensor library"            # by Adafruit
  "Adafruit Unified Sensor"       # DHT dependency
  "INA226_WE"                     # by wollewald
)
for lib in "${LIBS[@]}"; do
  # `arduino-cli lib install` is idempotent but prints noise; suppress the
  # "already installed" chatter so the log stays scannable.
  out=$(arduino-cli lib install "$lib" 2>&1) || {
    warn "  library '$lib' — install returned non-zero:"
    echo "$out" | sed 's/^/    /' | head -6
    continue
  }
  if echo "$out" | grep -qi "already installed"; then
    ok "  $lib (already installed)"
  else
    ok "  $lib"
  fi
done

# ─── 5. Serial-port group check (Linux) ───────────────────────────────────
if [ "$(uname)" = "Linux" ]; then
  if ! id -nG "$USER" | tr ' ' '\n' | grep -qx dialout; then
    warn "You are NOT in the 'dialout' group.  Arduino serial writes will fail."
    warn "Fix once (needs sudo, and you must log out + back in afterward):"
    warn "  sudo usermod -a -G dialout $USER"
  else
    ok "user is in dialout group — serial access ready"
  fi
fi

# ─── 6. Detect the Mega ───────────────────────────────────────────────────
# CH340 clones on Kali often report "Unknown" — first try the strict grep,
# then fall back to ANY serial USB port (ttyUSB* or ttyACM*).
say "Looking for a connected Arduino…"
PORT=""
BOARD_LINE=$(arduino-cli board list 2>&1 \
  | grep -Ei '(mega|CH340|arduino:avr)' \
  | head -1 || true)
if [ -n "$BOARD_LINE" ]; then
  PORT=$(echo "$BOARD_LINE" | awk '{print $1}')
  ok "detected $BOARD_LINE"
else
  # Fallback: pick first /dev/ttyUSB* or /dev/ttyACM* that exists
  for p in /dev/ttyUSB0 /dev/ttyUSB1 /dev/ttyACM0 /dev/ttyACM1; do
    if [ -e "$p" ]; then PORT="$p"; break; fi
  done
  if [ -n "$PORT" ]; then
    warn "board reports as 'Unknown' — falling back to $PORT"
  else
    warn "no Arduino currently plugged in.  Plug it in and re-run with --upload"
  fi
fi

# ─── 7. Compile ───────────────────────────────────────────────────────────
say "Compiling firmware…"
BUILD_OUT=$(arduino-cli compile --fqbn arduino:avr:mega "$INO_FILE" 2>&1) || {
  echo "$BUILD_OUT"; die "compile failed"
}
# Summarise: keep just the size line + any warnings/errors
echo "$BUILD_OUT" | grep -Ei "^(sketch|global|error|warning|used|program|data|maximum|will be)" | head -12
ok "firmware compiled"

# ─── 8. Optional: I²C address-scanner sketch ──────────────────────────────
if [ "$DO_SCAN" = "1" ] && [ -n "$PORT" ]; then
  say "Uploading I²C address scanner…"
  SCAN_DIR="$(mktemp -d)"
  SCAN_SKETCH="$SCAN_DIR/i2c_scan/i2c_scan.ino"
  mkdir -p "$(dirname "$SCAN_SKETCH")"
  cat > "$SCAN_SKETCH" << 'EOF'
#include <Wire.h>
void setup() {
  Serial.begin(115200);
  // Force internal pull-ups on SDA/SCL as a safety net (Mega defaults them ON
  // but flaky clones sometimes need it explicit).
  pinMode(20, INPUT_PULLUP);   // SDA
  pinMode(21, INPUT_PULLUP);   // SCL
  Wire.begin();
  Wire.setClock(50000);        // slow to 50 kHz — helps long jumper wires & flaky modules
  delay(200);
}
void loop() {
  Serial.println(F("--- I2C scan ---"));
  byte found = 0;
  for (byte addr = 1; addr < 127; addr++) {
    Wire.beginTransmission(addr);
    byte err = Wire.endTransmission();
    if (err == 0) {
      Serial.print(F("Found: 0x"));
      if (addr < 16) Serial.print('0');
      Serial.println(addr, HEX);
      found++;
    }
  }
  if (found == 0) {
    Serial.println(F("(no devices — check SDA=20 SCL=21 wiring & module VCC)"));
  }
  delay(2000);
}
EOF
  arduino-cli compile --fqbn arduino:avr:mega "$SCAN_DIR/i2c_scan" 2>&1 | tail -3
  arduino-cli upload  --fqbn arduino:avr:mega --port "$PORT" "$SCAN_DIR/i2c_scan"
  ok "scanner uploaded — open serial monitor at 115200 to see addresses:"
  echo "    arduino-cli monitor -p $PORT --config baudrate=115200"
  echo "  Expected for this rig:  0x40 (INA226)  and  0x68 (MPU6050 Support-A)."
  exit 0
fi

# ─── 9. Optional: upload the real firmware ────────────────────────────────
if [ "$DO_UPLOAD" = "1" ]; then
  [ -n "$PORT" ] || die "cannot upload — no Arduino detected"
  say "Uploading firmware to $PORT…"
  arduino-cli upload --fqbn arduino:avr:mega --port "$PORT" "$INO_FILE"
  ok "firmware uploaded"

  if [ "$DO_MONITOR" = "1" ]; then
    say "Streaming serial at 250000 baud (Ctrl-C to stop)…"
    arduino-cli monitor -p "$PORT" --config baudrate=250000
  fi
fi

# ─── 10. Next-step reminders ──────────────────────────────────────────────
say "Done."
echo
echo "Common follow-ups:"
[ -n "$PORT" ] && echo "  Upload:            bash arduino_setup.sh --upload"
[ -n "$PORT" ] && echo "  Upload + monitor:  bash arduino_setup.sh --monitor"
[ -n "$PORT" ] && echo "  I²C scan:          bash arduino_setup.sh --scan"
[ -n "$PORT" ] && echo "  Run the app:       (from project root) bash setup_and_run.sh --port $PORT"
[ -z "$PORT" ] && echo "  Plug the Arduino in and re-run with --upload."
