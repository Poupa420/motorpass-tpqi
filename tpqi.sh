#!/usr/bin/env bash
# TPQI — the ONE launcher (D-224). Run:  ./tpqi.sh   and type a number.
# Handles the venv, the ports (ttyUSB0 = Arduino Mega, ttyUSB1 = PZEM), env vars and folders.
cd "$(dirname "$0")" || exit 1
HERE="$PWD"
PY="$HERE/.venv/bin/python"
MEGA=/dev/ttyUSB0
PZEM=/dev/ttyUSB1
DATA="$HOME/Desktop/TPQI_Data"
HOMETEST="$HOME/Desktop/TPQI_HomeTest"

if [ -t 1 ]; then B="\033[1m"; G="\033[32m"; Y="\033[33m"; R="\033[31m"; N="\033[0m"; else B=""; G=""; Y=""; R=""; N=""; fi
ok()   { echo -e "  ${G}OK${N}  $*"; }
warn() { echo -e "  ${Y}!!${N}  $*"; }
bad()  { echo -e "  ${R}NO${N}  $*"; }
pause(){ echo; read -r -p "Press Enter to go back to the menu… " _; }

need_python() {
  if [ ! -x "$PY" ]; then
    bad "The program is not installed yet. Choose 5 (Install) first."
    return 1
  fi
}

check_ports() {
  local good=0
  if [ -e "$MEGA" ]; then ok "Arduino (rig) cable found ($MEGA)"; else bad "Arduino (rig) cable NOT found — plug the rig's USB cable in (the one to the Mega)"; good=1; fi
  if [ -e "$PZEM" ]; then ok "Power-meter cable found ($PZEM)"; else bad "Power-meter (PZEM) cable NOT found — plug the second USB cable in"; good=1; fi
  if [ $good -ne 0 ]; then
    warn "If both cables ARE plugged in: unplug both, plug the RIG first, wait 3 s, then the POWER METER."
  fi
  return $good
}

launch_app() {   # $1 = data folder
  echo
  echo -e "${B}Starting the TPQI app…${N}  (close the window to come back here)"
  unset QT_QPA_PLATFORM
  "$PY" -m app.main --port "$MEGA" --pzem-port "$PZEM" --data-dir "$1"
}

home_test() {
  need_python || return
  echo -e "${B}HOME TEST — smoke test, then the kettle trip test${N}"
  check_ports || { pause; return; }
  echo; echo "1/2  Smoke test (firmware, power meter, relay, watchdog) — about 1 minute…"
  if "$PY" scripts/hardware_smoke_test.py --port "$MEGA" --pzem-port "$PZEM" --toggle-ssr --check-watchdog; then
    ok "Smoke test PASSED"
  else
    bad "Smoke test FAILED — do not go to the shop with this rig. Keep the text above and ask for help."
    pause; return
  fi
  mkdir -p "$HOMETEST/calibration"
  cp -n "$DATA"/calibration/ct_*.json "$HOMETEST/calibration/" 2>/dev/null
  echo
  echo -e "2/2  ${B}Kettle trip test${N} (separate home folder — nothing goes into the real data):"
  echo "   1. Fill the kettle with water and plug it into the rig's MOTOR socket."
  echo "   2. In the app: Start → new motor (today's date #1) → nameplate: Rated current = 1.0 A, 230 V, 0.1 kW, class F."
  echo "   3. Cold R: type the kettle's resistance (any number). Then 'Cold-start PF' → Start."
  echo "   4. YOU SHOULD SEE: kettle runs ~1 s, then a RED 'SAFETY TRIP' banner and the kettle stops."
  echo "   5. Press Start again → it must REFUSE. Press 'Reset trip' → banner goes."
  echo "   PASS = all of that happened. FAIL = the kettle kept running → do not test motors."
  read -r -p "Press Enter to open the app… " _
  launch_app "$HOMETEST"
  if ls "$HOMETEST"/data/*/trip.json >/dev/null 2>&1; then ok "A trip was recorded (trip.json found) — PASS"; else bad "No trip recorded — the test did not pass"; fi
  pause
}

shop_day() {
  need_python || return
  echo -e "${B}SHOP DAY${N}"
  check_ports || { pause; return; }
  if ls "$DATA"/calibration/ct_*.json >/dev/null 2>&1; then ok "Meter calibration found"; else warn "No meter calibration yet — do Calibration ▾ → CT calibration first"; fi
  echo
  echo "  FIRST, before any motor: Calibration ▾ → Meter phase check (run capacitor)."
  echo "  Rules: motor UNCOUPLED · never above mains · never a locked shaft · UNPLUG before touching."
  read -r -p "Press Enter to open the app… " _
  launch_app "$DATA"
  pause
}

reports() {
  need_python || return
  echo -e "${B}AFTER SHOP DAY — building every report${N}"
  export MPLBACKEND=Agg
  echo "1/3  Coast-down from the day's vibration recordings…"; "$PY" -m scripts.coastdown_report "$DATA" || warn "coast-down step had a problem (see above)"
  echo "2/3  Loss budget, energy, before/after comparisons…";  "$PY" -m scripts.energy_report "$DATA" || warn "energy step had a problem (see above)"
  echo "3/3  Validation bundle (all charts)…";                  "$PY" scripts/validation_bundle.py "$DATA" | tail -14
  local idx; idx=$(ls -dt "$DATA"/reports/validation_bundle_*/index.html 2>/dev/null | head -1)
  [ -n "$idx" ] && ok "Charts: $idx" && command -v xdg-open >/dev/null && xdg-open "$idx" >/dev/null 2>&1 &
  pause
}

run_tests() {
  need_python || return
  echo -e "${B}Running every test (about 1–2 minutes)…${N}"
  if QT_QPA_PLATFORM=offscreen MPLBACKEND=Agg "$PY" -m pytest -q -p no:cacheprovider 2>&1 | tail -3; then :; fi
  pause
}

install() {
  echo -e "${B}INSTALL / REPAIR (first time only, needs internet)${N}"
  command -v python3 >/dev/null || { bad "python3 is missing: sudo apt install python3 python3-venv"; pause; return; }
  [ -d .venv ] || python3 -m venv .venv
  .venv/bin/pip install --quiet --upgrade pip && .venv/bin/pip install --quiet -r requirements.txt \
    && ok "Installed." || bad "Install failed — keep the text above."
  pause
}

motorpass() {
  echo -e "${B}MOTORPASS WORKSHOP — identify motor, test, compare, report, update card${N}"
  "$PY" -m app.workshop --data-dir "$HOME/Desktop/TPQI_Data"
}

while true; do
  clear 2>/dev/null
  echo -e "${B}TPQI — rewound-motor test bench${N}"
  echo
  echo "  1) Home test        (smoke test + kettle trip test — the night before)"
  echo "  2) Start shop day   (opens the app on the real data folder)"
  echo "  3) After shop day   (build all reports: coast-down, energy, charts)"
  echo "  4) Run tests        (checks the software, ~2 minutes)"
  echo "  5) Install / repair (first time only)"
  echo "  6) MotorPass Workshop (motor cards: scan, test, compare, report)"
  echo "  0) Quit"
  echo
  read -r -p "Type a number and press Enter: " choice
  case "$choice" in
    1) home_test ;;
    2) shop_day ;;
    3) reports ;;
    4) run_tests ;;
    5) install ;;
    6) motorpass ;;
    0|q|Q) exit 0 ;;
    *) echo "Please type a number from 0 to 6."; sleep 1 ;;
  esac
done
