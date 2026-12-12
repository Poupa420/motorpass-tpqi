/*
 * ENGI401 TPQI Diagnostic Station — Arduino Mega 2560 firmware
 * =============================================================
 *
 * Streams two lines on Serial (USB → PC) at **250000 baud** (NOT 115200):
 *
 *   S,V,I_pzem,P,PF,HZ,RPM,T1,T2,T3,TAMB,SOUND,FLOW,FLOWPULSES     @ 5 Hz
 *   V,ax1,ay1,az1,ax2,ay2,az2                                      @ ~100 Hz
 *
 * No units are converted on the Arduino — raw values only. All corrections
 * (÷N loops, clamp calibration, RMS, band notes) happen on the PC.
 *
 * Peripherals & pin map:
 *   PZEM-004T v3 (100A CT)   Serial1 (RX1 pin 19, TX1 pin 18)      9600 baud
 *   MPU6050 @ 0x68 (SupportA) I2C — SDA 20, SCL 21   ONE MPU only (per D-17)
 *   MAX6675 × 3 (K-type)      SPI — SCK 52, SO 50; CS pins 7, 8, 9
 *   (DHT22 ambient removed from the rig — D-155; TAMB field sent as nan)
 *   A3144 hall (RPM)          digital pin  2 (INT0 external interrupt)
 *   Flow YF-S201 pulse        digital pin  3 (INT1 external interrupt)
 *   (MAX9814 mic removed from the rig — D-148; SOUND field sent as nan)
 *   DS3231 RTC                I2C — 0x68 conflicts with MPU!  →   use software
 *                             address by adding a small logic offset (see NOTE)
 *   microSD SPI               CS pin 53 (Mega hardware SS)
 *
 *   NOTE — DS3231 shares I2C 0x68 with an MPU. Options:
 *     (a) Put DS3231 on the second I2C via I2C multiplexer (TCA9548).
 *     (b) Drop DS3231 from Arduino and rely on the PC KKTC anchor (COWORK §3).
 *        This firmware uses (b) — RTC support commented out.
 *
 * Libraries used (Arduino Library Manager):
 *   MPU6050 by Electronic Cats               (or I2Cdevlib MPU6050)
 *   PZEM004Tv30 by Jakub Mandula             https://github.com/mandulaj/PZEM-004T-v30
 *   max6675 library by Adafruit               (#include <max6675.h>)
 *
 * COMPILING: Board = Arduino Mega 2560; Programmer = AVRISP mkII; port = your COM.
 */

#include <Wire.h>
#include <SPI.h>
#include <MPU6050.h>
#include <PZEM004Tv30.h>
#include <max6675.h>
#include <INA226_WE.h>       // https://github.com/wollewald/INA226_WE (Arduino Library Manager)

// ────────── configuration ──────────
#define SERIAL_BAUD          250000UL      // COWORK §3 — NOT 115200
#define PZEM_RX_PIN          19            // Serial1 RX
#define PZEM_TX_PIN          18            // Serial1 TX
#define PIN_HALL             2             // INT0
// D-95: PIN_FLOW retired — pump flow meter removed from the project.
// The pin (D3 / INT1) is left unconfigured; a future revision may reuse
// it for another purpose. #define kept commented for the record.
// #define PIN_FLOW             3             // (was INT1 for YF-S201)
#define PIN_TC1_CS           7
#define PIN_TC2_CS           8
#define PIN_TC3_CS           9

// D-17: single MPU on Support-A only (thick vibration pads + heavy rig make
// the leg-baseline MPU redundant).  AD0 is left floating so the default 0x68
// address is used.
#define MPU_ADDR_MOUNT       0x68          // Support-A motor mount (was 0x69)
#define INA226_I2C_ADDR      0x44          // INA226 default (A0=A1=GND)

#define PIN_SSR_MOTOR        22            // SSR-25DA control (motor mains)
#define PIN_RELAY_TEST       23            // 5V relay (INA226 test-circuit isolation)

#define SLOW_INTERVAL_MS     200           //  5 Hz
#define VIB_INTERVAL_MS      10            // 100 Hz
// D-95: FLOW_K_PULSES_PER_L retired with the YF-S201 flow meter.
#define RPM_PULSES_PER_REV   1             // one magnet on shaft

// D-73 (Option A): 250 Hz vibration burst on `T1` command from PC.
// D-84 (PART C5): burst extended 500 → 2000 ms. Frequency resolution
// improves 2 Hz → 0.5 Hz. Serial cost: 500 samples · ~30 chars = 15 KB
// over 2 s = 7.5 KB/s peak, well under the 25 KB/s ceiling. No Arduino
// buffer needed — samples are streamed line-by-line as captured.
#define BURST_VIB_INTERVAL_MS  4           // 250 Hz burst rate
#define BURST_DURATION_MS      2000        // was 500 (PART C5 / D-84)

// D-84 (PART C1): explicit DLPF configuration. MPU6050 initialize() does
// NOT set DLPF; the hardware POR default is DLPF_CFG=0 → 260 Hz accel
// bandwidth → all historical vibration data at 100 Hz sampling was aliased.
// Fix: 44 Hz bandwidth for the 100 Hz continuous stream (Nyquist 50 Hz,
// clean), and 94 Hz bandwidth during the 250 Hz burst (Nyquist 125 Hz,
// still clean and preserves the 2× and 3× shaft harmonics up to ~94 Hz).
#define MPU_DLPF_CONTINUOUS   3            // 44 Hz bandwidth (100 Hz stream)
#define MPU_DLPF_BURST        2            // 94 Hz bandwidth (250 Hz burst)

// ────────── globals ──────────
MPU6050        mpuMount(MPU_ADDR_MOUNT);
PZEM004Tv30    pzem(Serial1);              // pin 19/18 (RX1=19←PZEM-TX, TX1=18→PZEM-RX)
// MAX6675 library ctor: MAX6675(SCK, CS, SO)
MAX6675        tc1(52, PIN_TC1_CS, 50);
MAX6675        tc2(52, PIN_TC2_CS, 50);
MAX6675        tc3(52, PIN_TC3_CS, 50);
INA226_WE      ina226(INA226_I2C_ADDR);
bool           g_ina226_ok = false;

volatile unsigned long g_hall_pulses = 0;
// D-95: g_flow_pulses retired (no flow ISR).
unsigned long          g_last_slow_ms = 0;
unsigned long          g_last_vib_ms  = 0;
unsigned long          g_last_rpm_ms  = 0;
unsigned long          g_last_hall    = 0;
// D-95: g_last_flow retired (no flow ISR anymore).

// D-73 Option A burst state
bool          g_burst_active      = false;
unsigned long g_burst_start_ms    = 0;
static bool g_force_mpu_fail = false;   // D-181: "D5" test command — exercise the recovery path
unsigned long g_last_burst_vib_ms = 0;

void ISR_hall() { g_hall_pulses++; }
// D-95: ISR_flow retired.

// ────────── raw MODBUS PZEM read (library returns NaN reliably; raw works) ──────────
static uint16_t pzem_crc16(const uint8_t *buf, uint8_t len) {
    uint16_t crc = 0xFFFF;
    for (uint8_t i = 0; i < len; i++) {
        crc ^= buf[i];
        for (uint8_t j = 0; j < 8; j++) {
            if (crc & 1) { crc >>= 1; crc ^= 0xA001; } else crc >>= 1;
        }
    }
    return crc;
}

// D-112: per-field last-successful-read timestamps (millis()); 0 = never.
unsigned long g_pzem_v_ok_ms  = 0;
unsigned long g_pzem_i_ok_ms  = 0;
unsigned long g_pzem_p_ok_ms  = 0;
unsigned long g_pzem_hz_ok_ms = 0;
unsigned long g_pzem_pf_ok_ms = 0;

// D-147: non-blocking Modbus engine. The old reader blocked loop() up to
// 80 ms per slow tick waiting for the reply, which (a) starved the 100 Hz
// vibration stream (47 Hz measured on the rig) and (b) dropped replies that
// arrive after 80 ms — mandulaj/PZEM-004T-v30 waits 100 ms
// (PZEM_DEFAULT_READ_TIMEOUT), and the rig showed V/I ages of 4–8 s.
// Now: send one request, collect bytes across loop() passes, parse when the
// frame is complete or give up after PZEM_REPLY_TIMEOUT_MS, then the next
// register. Values hold last-good between reads (D-21).
const unsigned long PZEM_REPLY_TIMEOUT_MS = 150UL;  // library 100 ms + margin (UNSOURCED margin)
const unsigned long PZEM_GAP_MS           = 20UL;   // pause between requests (UNSOURCED)
static float g_V = 0.0f, g_I = 0.0f, g_P = 0.0f, g_PF = 0.0f, g_HZ = 0.0f;
static const uint16_t PZ_REG[5] = {0x0000, 0x0001, 0x0003, 0x0007, 0x0008};
static const uint8_t  PZ_N[5]   = {1, 2, 2, 1, 1};
static uint8_t  g_pz_step = 0, g_pz_n = 0, g_pz_total = 0, g_pz_resp[16];
static bool     g_pz_wait = false;
static unsigned long g_pz_t_req = 0, g_pz_t_done = 0;
static unsigned long g_pz_ok = 0, g_pz_fail = 0, g_pz_maxlat = 0;
static bool g_pz_debug = false;   // D-147: D1/D0 toggle failed-frame dumps

static void pzem_send() {
    while (Serial1.available()) Serial1.read();
    uint16_t reg = PZ_REG[g_pz_step];
    uint8_t req[8] = {0xF8, 0x04, (uint8_t)(reg >> 8), (uint8_t)(reg & 0xFF),
                      0x00, PZ_N[g_pz_step], 0, 0};
    uint16_t crc = pzem_crc16(req, 6);
    req[6] = crc & 0xFF; req[7] = (crc >> 8) & 0xFF;
    Serial1.write(req, 8);                  // 8 bytes fit the TX buffer: no wait
    g_pz_t_req = millis(); g_pz_n = 0;
    g_pz_total = 3 + PZ_N[g_pz_step] * 2 + 2;
    g_pz_wait = true;
}

// Returns the register value, or 0xFFFFFFFF for a bad frame.
static uint32_t pzem_parse() {
    uint8_t nb = PZ_N[g_pz_step] * 2;
    const uint8_t *r = g_pz_resp;
    // D-119: general address 0xF8 is answered with 0xF8 or the unit's own 0x01.
    if ((r[0] != 0xF8 && r[0] != 0x01) || r[1] != 0x04 || r[2] != nb) return 0xFFFFFFFFUL;
    uint16_t got_crc = r[3 + nb] | ((uint16_t)r[4 + nb] << 8);
    if (got_crc != pzem_crc16(r, 3 + nb)) return 0xFFFFFFFFUL;
    if (nb == 2) return ((uint32_t)r[3] << 8) | r[4];
    uint16_t w0 = ((uint16_t)r[3] << 8) | r[4];   // low word
    uint16_t w1 = ((uint16_t)r[5] << 8) | r[6];   // high word
    return ((uint32_t)w1 << 16) | w0;
}

static void pzem_service() {
    unsigned long now = millis();
    if (!g_pz_wait) {
        if (now - g_pz_t_done >= PZEM_GAP_MS) pzem_send();
        return;
    }
    while (Serial1.available() && g_pz_n < g_pz_total) g_pz_resp[g_pz_n++] = Serial1.read();
    uint32_t r = 0xFFFFFFFFUL;
    if (g_pz_n >= g_pz_total) r = pzem_parse();
    else if (now - g_pz_t_req <= PZEM_REPLY_TIMEOUT_MS) return;     // still waiting
    if (r != 0xFFFFFFFFUL) {
        g_pz_ok++;
        if (now - g_pz_t_req > g_pz_maxlat) g_pz_maxlat = now - g_pz_t_req;
        switch (g_pz_step) {
            case 0: g_V  = (r & 0xFFFF) * 0.1f;  g_pzem_v_ok_ms  = now; break;
            case 1: g_I  = r * 0.001f;           g_pzem_i_ok_ms  = now; break;
            case 2: g_P  = r * 0.1f;             g_pzem_p_ok_ms  = now; break;
            case 3: g_HZ = (r & 0xFFFF) * 0.1f;  g_pzem_hz_ok_ms = now; break;
            case 4: g_PF = (r & 0xFFFF) * 0.01f; g_pzem_pf_ok_ms = now; break;
        }
    } else {
        g_pz_fail++;
        if (g_pz_debug) {                           // D-147: "D1" dumps failed frames
            Serial.print(F("# pz_fail step=")); Serial.print(g_pz_step);
            Serial.print(F(" n=")); Serial.print(g_pz_n); Serial.print(F(" t=")); Serial.print(now - g_pz_t_req);
            for (uint8_t k = 0; k < g_pz_n; k++) { Serial.print(' '); Serial.print(g_pz_resp[k], HEX); }
            Serial.println();
        }
    }
    g_pz_wait = false; g_pz_t_done = now;
    // D-147: a corrupt reply is retried (up to 2 more times) before moving on,
    // so one noisy field does not go stale for a whole extra round.
    static uint8_t tries = 0;
    if (r == 0xFFFFFFFFUL && ++tries < 3) return;
    tries = 0;
    g_pz_step = (g_pz_step + 1) % 5;
}

// D-112 helper: returns age in ms since last successful read of `last_ok_ms`,
// or -1 sentinel if the register has never been read.
static long pzem_age_ms(unsigned long last_ok_ms, unsigned long now) {
    if (last_ok_ms == 0UL) return -1;   // never read successfully
    // D-147: a register can be stamped after the `now` taken at the top of
    // loop(), so that `now` can precede the stamp (ages of -12 ms seen on the rig).
    // Callers pass a fresh millis(); a read in this same instant is age 0.
    long a = (long)(now - last_ok_ms);
    return a < 0 ? 0 : a;
}

// D-147 (P1): host-silence watchdog. Every line from the PC (including the
// silent heartbeat "H", sent ~1 Hz by the app) refreshes g_last_host_ms; if
// the SSR is ON and the PC has been silent for HOST_TIMEOUT_MS, the firmware
// opens the SSR itself. UNSOURCED engineering choice: 5 missed 1 s beats.
const unsigned long HOST_TIMEOUT_MS = 5000UL;
unsigned long g_last_host_ms = 0;

// ────────── setup ──────────
static uint16_t tc_word(uint8_t cs);
static bool tc_bus_idle();
void setup() {
    Serial.begin(SERIAL_BAUD);
    Serial1.begin(9600);                   // PZEM

    Wire.begin();
    // Recover from SDA-stuck-low after power cycle: reset the bus if any
    // transaction takes longer than 3 ms (MPU/INA226 are normally < 0.5 ms).
    Wire.setWireTimeout(5000 /* µs */, false /* don't auto-reset — avoids scrambling devices during the 127-addr scan */);
    delay(100);

    Serial.println();
    Serial.println(F("========================================"));
    Serial.println(F("ENGI401 STARTUP"));
    Serial.println(F("========================================"));
    // D-100 flash-verification: firmware build identifier so the app +
    // hardware_smoke_test.py can detect a stale flash. Bump FIRMWARE_BUILD
    // on every wire-format or hardware-configuration-affecting change.
    Serial.println(F("FIRMWARE_BUILD 2026-10-24 D181"));
    Serial.println(F("FIRMWARE_CAPS DLPF_CONTINUOUS=44Hz DLPF_BURST=94Hz FLOW=off AGES=on HEARTBEAT=5000ms TAMB=removed"));


    // -------------------------------------------------
    // Scan I2C bus
    // -------------------------------------------------
    Serial.println(F("Scanning I2C bus..."));

    byte found = 0;

    for (byte address = 1; address < 127; address++) {

        Wire.beginTransmission(address);

        if (Wire.endTransmission() == 0) {

            Serial.print(F("Found device at 0x"));

            if (address < 16)
                Serial.print('0');

            Serial.println(address, HEX);

            found++;
        }
    }

    if (found == 0) {
        Serial.println(F("ERROR: NO I2C DEVICES FOUND"));
    }

    Serial.println();

    // -------------------------------------------------
    // MPU6050
    // -------------------------------------------------

    Serial.println(F("Checking MPU6050..."));

    mpuMount.initialize();

    // D-100 (PART S1): testConnection() reads WHO_AM_I and compares to 0x68.
    // Some MPU6050 clones return 0x70/0x72 for WHO_AM_I and testConnection()
    // returns FALSE even though the device is fully functional. Historical
    // evidence: banner logged 'MPU6050 NOT FOUND' on every session from
    // 2026-07-25 onward while raw vib CSVs continued to receive real
    // gravity-sensitive samples (154 552 rows on 2026-08-30). Under the
    // previous gate the D-84 DLPF-44Hz continuous setting was SKIPPED on
    // hardware — the alias fix never took effect. Removing the gate: the
    // I2C bus scan above confirms device presence at 0x68; the DLPF write
    // is idempotent and safe.
    const bool testconn_ok = mpuMount.testConnection();
    if (testconn_ok) {
        Serial.println(F("MPU6050 OK (WHO_AM_I matched)"));
    } else {
        Serial.println(F("WARN: MPU6050 WHO_AM_I mismatch — clone chip suspected"));
        Serial.println(F("      (continuing; DLPF write attempted regardless)"));
    }
    // D-84 + D-100: set DLPF unconditionally. MPU6050::initialize() leaves
    // DLPF at hardware POR default 260 Hz, which aliases the 100 Hz stream.
    mpuMount.setDLPFMode(MPU_DLPF_CONTINUOUS);
    Serial.print(F("MPU DLPF set to mode "));
    Serial.print(MPU_DLPF_CONTINUOUS);
    Serial.println(F(" (44 Hz bandwidth for 100 Hz stream)"));

    Serial.println();

    // -------------------------------------------------
    // INA226
    // -------------------------------------------------

    Serial.println(F("Checking INA226..."));

    // The 127-address I2C scan above can leave a residual timeout flag or
    // a bus-busy state that makes init() fail on the first attempt even when
    // the device is present.  One retry with a short settle is enough.
    bool ina_ok = ina226.init();
    if (!ina_ok) {
        delay(50);
        Wire.clearWireTimeoutFlag();
        ina_ok = ina226.init();
    }
    if (ina_ok) {

        Serial.println(F("INA226 OK"));

        // Shunt = 100 mΩ (module built-in)
        ina226.setResistorRange(0.1, 2.0);
        ina226.setAverage(INA226_AVERAGE_16);

        g_ina226_ok = true;

    } else {

        Serial.println(F("ERROR: INA226 NOT FOUND"));

    }

    // MAX6675 modules — no begin() needed

    pinMode(PIN_HALL, INPUT_PULLUP);
    // D-169: pull-up on the shared MAX6675 SO line. A chip that is not
    // really selected (CS wire open) leaves SO floating; a floating 0x0000
    // passed the D-163 frame check as a "valid" 0.00 degC. With the pull-up
    // a silent chip reads 0xFFFF (D15 = 1) and is rejected -> NaN.
    pinMode(50, INPUT_PULLUP);
    // D-95: PIN_FLOW pinMode retired.

    attachInterrupt(digitalPinToInterrupt(PIN_HALL), ISR_hall, RISING);
    // D-95: flow interrupt retired.

    pinMode(PIN_SSR_MOTOR, OUTPUT);
    digitalWrite(PIN_SSR_MOTOR, LOW);

    pinMode(PIN_RELAY_TEST, OUTPUT);
    digitalWrite(PIN_RELAY_TEST, HIGH);

    delay(500);

    Serial.println(F("# ENGI401 rig ready @ 250000 baud"));
}

// ────────── command channel (PC → Arduino) ──────────
// Very small ASCII protocol so the app can flip the SSR and the 5V relay:
//   M1  → energise motor mains (SSR ON)
//   M0  → de-energise motor mains (SSR OFF)
//   R1  → close the INA226 test relay (connect winding to test circuit)
//   R0  → open the INA226 test relay (isolate)
// Each command ends with '\n'. Firmware echoes ACK/NAK for the app to log.
static void handleCommand(const char *cmd) {
    if (!cmd[0]) return;
    if      (!strcmp(cmd, "M1")) { digitalWrite(PIN_SSR_MOTOR, HIGH); Serial.println(F("# ACK M1")); }
    else if (!strcmp(cmd, "M0")) { digitalWrite(PIN_SSR_MOTOR, LOW);  Serial.println(F("# ACK M0")); }
    else if (!strcmp(cmd, "R1")) { digitalWrite(PIN_RELAY_TEST, LOW); Serial.println(F("# ACK R1")); }
    else if (!strcmp(cmd, "R0")) { digitalWrite(PIN_RELAY_TEST, HIGH);Serial.println(F("# ACK R0")); }
    else if (!strcmp(cmd, "H"))  { /* D-147 heartbeat: refresh only, no reply */ }
    else if (cmd[0] == 'D' && cmd[1] == '3') {   // D-169: "D3 <pin>" raw TC read on any CS pin
        int pin = atoi(cmd + 2);                   // for moving a CS wire to isolate pin vs wire
        bool ok = (pin >= 7 && pin <= 9) || (pin >= 24 && pin <= 49);   // never 22/23 (SSR, relay)
        if (!ok) { Serial.println(F("# NAK D3 pin must be 7-9 or 24-49")); return; }
        pinMode(pin, OUTPUT); digitalWrite(pin, HIGH);
        for (uint8_t n = 0; n < 5; n++) {
            bool idle = tc_bus_idle();
            uint16_t w = tc_word(pin);
            Serial.print(F("# tc_d3 pin=")); Serial.print(pin);
            Serial.print(F(" idle=")); Serial.print(idle);
            Serial.print(F(" word=0x")); Serial.print(w, HEX);
            Serial.print(F(" valid=")); Serial.print((w & 0x8006) == 0);
            Serial.print(F(" degC=")); Serial.println((w >> 3) * 0.25);
            delay(250);                            // one conversion (220 ms max) between reads
        }
    }
    else if (!strcmp(cmd, "D5")) { g_force_mpu_fail = true; Serial.println(F("# ACK D5 forcing MPU recovery")); }
    else if (!strcmp(cmd, "D2")) {                 // D-157: raw MAX6675 words, per CS
        const uint8_t cs[3] = {PIN_TC1_CS, PIN_TC2_CS, PIN_TC3_CS};
        for (uint8_t k = 0; k < 3; k++) {
            digitalWrite(cs[k], LOW); delayMicroseconds(10);
            uint16_t w = 0;
            for (int8_t b = 15; b >= 0; b--) {
                digitalWrite(52, LOW); delayMicroseconds(10);
                if (digitalRead(50)) w |= (1u << b);
                digitalWrite(52, HIGH); delayMicroseconds(10);
            }
            digitalWrite(cs[k], HIGH);
            Serial.print(F("# tc_raw cs=")); Serial.print(cs[k]);
            Serial.print(F(" word=0x")); Serial.print(w, HEX);
            Serial.print(F(" open_bit=")); Serial.print((w >> 2) & 1);
            Serial.print(F(" degC=")); Serial.println((w >> 3) * 0.25);
        }
    }
    else if (!strcmp(cmd, "D1")) { g_pz_debug = true;  Serial.println(F("# ACK D1")); }
    else if (!strcmp(cmd, "D0")) { g_pz_debug = false; Serial.println(F("# ACK D0")); }
    else if (!strcmp(cmd, "T1")) {
        // D-84 (PART C1): widen DLPF to 94 Hz for the burst so 2×/3× shaft
        // harmonics up to Nyquist 125 Hz survive.
        mpuMount.setDLPFMode(MPU_DLPF_BURST);
        g_burst_active      = true;
        g_burst_start_ms    = millis();
        g_last_burst_vib_ms = g_burst_start_ms;
        Serial.println(F("# ACK T1"));
        Serial.print(F("# burst_start "));
        Serial.print(BURST_DURATION_MS);
        Serial.println(F("ms 250Hz vib DLPF=94Hz"));
    }
    else                          { Serial.print(F("# NAK ")); Serial.println(cmd); }
}

static void pollCommands() {
    static char buf[16];
    static uint8_t idx = 0;
    while (Serial.available()) {
        char c = (char)Serial.read();
        if (c == '\n' || c == '\r') {
            buf[idx] = 0;
            if (idx > 0) { g_last_host_ms = millis(); handleCommand(buf); }
            idx = 0;
        } else if (idx < sizeof(buf) - 1) {
            buf[idx++] = c;
        }
    }
}

// D-163: own MAX6675 read with frame validation. On the rig CS8 returned
// 28 → 56 → 114 °C (×1, ×2, ×4): the same reading shifted by extra SCK
// edges (noise on that board's clock wire). Datasheet frame: D15 dummy = 0,
// D1 device ID = 0, D2 = open thermocouple. A frame is accepted only if those
// fixed bits are right AND two back-to-back reads agree (the chip holds its
// last conversion, so two clean reads are identical). Otherwise NaN.
static uint16_t tc_word(uint8_t cs) {
    digitalWrite(cs, LOW); delayMicroseconds(20);
    uint16_t w = 0;
    for (int8_t b = 15; b >= 0; b--) {
        digitalWrite(52, LOW); delayMicroseconds(20);
        if (digitalRead(50)) w |= (1u << b);
        digitalWrite(52, HIGH); delayMicroseconds(20);
    }
    digitalWrite(cs, HIGH);
    return w;
}
static unsigned long g_tc_rejects[3] = {0, 0, 0};
static unsigned long g_tc_bus_busy = 0;
// D-169: bus-idle check. With every CS high no chip may drive SO, so 16
// clocks must read 0xFFFF (pull-up). Anything else = a chip whose CS input
// floats is still shifting out (rig: CS8/CS9 words were CS7's word shifted
// by 2 and 4 bits, and fully shifted-out 0x0000 read as "0.00 degC").
static bool tc_bus_idle() {
    uint16_t w = 0;
    for (int8_t b = 15; b >= 0; b--) {
        digitalWrite(52, LOW); delayMicroseconds(20);
        if (digitalRead(50)) w |= (1u << b);
        digitalWrite(52, HIGH); delayMicroseconds(20);
    }
    return w == 0xFFFF;
}
static float tc_read(uint8_t cs, uint8_t k) {
    if (!tc_bus_idle()) { g_tc_bus_busy++; g_tc_rejects[k]++; return NAN; }
    uint16_t a = tc_word(cs);
    delayMicroseconds(50);
    uint16_t b = tc_word(cs);
    if (a != b || (a & 0x8002) != 0) { g_tc_rejects[k]++; return NAN; }
    if (a & 0x0004) return NAN;                  // open thermocouple
    return (a >> 3) * 0.25f;
}

// D-176: MPU freeze guard. On motor 24102026#1 the MPU stopped answering
// while the bolts were loosened (loose lead): every getMotion6() then hit the
// 5 ms Wire timeout (loop fell to 77 Hz) and, because the library ignores the
// failed read, returned the SAME stale buffer for 8 min — stored as 0.0 mm/s.
// A read is bad if it timed out or the raw triple has not changed for
// MPU_FROZEN_N reads in a row. Bad reads go out as nan; re-init <= 1 / s.
#define MPU_FROZEN_N 50   // UNSOURCED: 0.5 s at 100 Hz. A live MPU at rest shows
                          // ~80 counts sd (0.005 g, rig 2026-10-24), so 50
                          // bit-identical triples in a row never happen for real.
static int16_t g_mpu_last[3] = {0, 0, 0};
static uint16_t g_mpu_same = 0;
static uint8_t g_mpu_fresh = 0;
static bool g_mpu_failed = false;
static unsigned long g_mpu_reinit_ms = 0;
// D-181: escalating self-recovery. Rig 2026-10-24: motor switching noise
// glitched the I2C bus and twice LATCHED the MPU (frozen 0.29 g) so that the
// D-176 soft re-init could not clear it — only a USB power cycle did. Now:
// I2C bus clear + DEVICE_RESET + re-init, retried every 1 s, never blocking.
static uint8_t g_mpu_rec_stage = 0;          // 0 = idle, 1 = waiting after DEVICE_RESET
static unsigned long g_mpu_rec_ms = 0;
static unsigned long g_mpu_resets = 0;
#define MPU_RESET_WAIT_MS 100   // RM-MPU-6000A rev 4.2: wait after PWR_MGMT_1 DEVICE_RESET before access (100 ms)
#define MPU_RECOVER_N 10        // UNSOURCED: 10 changing samples (0.1 s) before declaring recovered

static void i2c_bus_clear() {
    // NXP UM10204 §3.1.16 "Bus clear": a slave holding SDA low is released by
    // up to nine SCL pulses, then a STOP. Open-drain emulation: drive LOW via
    // OUTPUT, release via INPUT_PULLUP (never drive HIGH against a device).
    Wire.end();
    pinMode(SDA, INPUT_PULLUP); pinMode(SCL, INPUT_PULLUP);
    delayMicroseconds(10);
    for (uint8_t i = 0; i < 9 && digitalRead(SDA) == LOW; i++) {
        pinMode(SCL, OUTPUT); digitalWrite(SCL, LOW); delayMicroseconds(5);
        pinMode(SCL, INPUT_PULLUP); delayMicroseconds(5);
    }
    pinMode(SDA, OUTPUT); digitalWrite(SDA, LOW); delayMicroseconds(5);   // STOP:
    pinMode(SCL, INPUT_PULLUP); delayMicroseconds(5);                     // SDA rises
    pinMode(SDA, INPUT_PULLUP); delayMicroseconds(5);                     // while SCL high
    Wire.begin();
    Wire.setWireTimeout(5000 /* µs */, false);
}

static bool mpu_read(int16_t &ax, int16_t &ay, int16_t &az) {
    const unsigned long now = millis();
    if (g_mpu_rec_stage == 1) {                       // chip resetting: do not touch the bus
        if (now - g_mpu_rec_ms < MPU_RESET_WAIT_MS) return false;
        mpuMount.initialize();
        mpuMount.setDLPFMode(g_burst_active ? MPU_DLPF_BURST : MPU_DLPF_CONTINUOUS);
        Wire.clearWireTimeoutFlag();
        g_mpu_rec_stage = 0; g_mpu_same = 0; g_mpu_fresh = 0;
        return false;
    }
    int16_t gx, gy, gz;
    Wire.clearWireTimeoutFlag();
    mpuMount.getMotion6(&ax, &ay, &az, &gx, &gy, &gz);
    const bool timed_out = Wire.getWireTimeoutFlag();
    Wire.clearWireTimeoutFlag();
    if (ax == g_mpu_last[0] && ay == g_mpu_last[1] && az == g_mpu_last[2]) {
        if (g_mpu_same < 65535) g_mpu_same++;
        g_mpu_fresh = 0;
    } else {
        g_mpu_same = 0;
        if (g_mpu_fresh < 255) g_mpu_fresh++;
    }
    g_mpu_last[0] = ax; g_mpu_last[1] = ay; g_mpu_last[2] = az;
    // Failed stays failed until MPU_RECOVER_N changing samples in a row (a
    // latched chip gives ONE new reading after a wake, then repeats it).
    if (g_force_mpu_fail) { g_force_mpu_fail = false; g_mpu_same = MPU_FROZEN_N; g_mpu_fresh = 0; }
    const bool bad = timed_out || g_mpu_same >= MPU_FROZEN_N ||
                     (g_mpu_failed && g_mpu_fresh < MPU_RECOVER_N);
    if (bad != g_mpu_failed) {
        g_mpu_failed = bad;
        if (bad) Serial.println(F("# sensor_fail MPU"));
        else     Serial.println(F("# sensor_recovered MPU"));
    }
    if (bad && !(g_mpu_failed && !timed_out && g_mpu_same == 0 && g_mpu_fresh > 0) &&
        now - g_mpu_reinit_ms >= 1000UL) {
        g_mpu_reinit_ms = now;
        g_mpu_resets++;
        Serial.print(F("# mpu_recover bus_clear+device_reset n=")); Serial.println(g_mpu_resets);
        i2c_bus_clear();
        mpuMount.reset();                             // PWR_MGMT_1 DEVICE_RESET
        g_mpu_rec_stage = 1; g_mpu_rec_ms = now;
    }
    return !bad;
}
static void print_g(bool ok, int16_t v) {
    Serial.print(',');
    if (ok) Serial.print(v / 16384.0, 4); else Serial.print(F("nan"));
}

// ────────── loop ──────────
void loop() {
    static unsigned long t_pass = 0, g_pass_max_us = 0;
    unsigned long t_us = micros();
    if (t_pass && t_us - t_pass > g_pass_max_us) g_pass_max_us = t_us - t_pass;
    t_pass = t_us;
    pollCommands();
    pzem_service();                                   // D-147: never blocks
    unsigned long now = millis();
    if (digitalRead(PIN_SSR_MOTOR) == HIGH && now - g_last_host_ms > HOST_TIMEOUT_MS) {
        digitalWrite(PIN_SSR_MOTOR, LOW);
        Serial.println(F("# WATCHDOG M0 host silent"));
    }

    // D-73 Option A: 250 Hz burst overrides normal 100 Hz stream during burst window.
    if (g_burst_active) {
        if (now - g_burst_start_ms >= BURST_DURATION_MS) {
            g_burst_active = false;
            // D-84 (PART C1): restore narrow DLPF for the 100 Hz stream.
            mpuMount.setDLPFMode(MPU_DLPF_CONTINUOUS);
            Serial.println(F("# burst_end DLPF=44Hz restored"));
        } else if (now - g_last_burst_vib_ms >= BURST_VIB_INTERVAL_MS) {
            // D-174: fixed 4 ms grid (was `= now`: rig burst gave 474 samples,
            // 237 Hz average, with 5–17 ms holes, while the FFT assumed 250 Hz).
            g_last_burst_vib_ms += BURST_VIB_INTERVAL_MS;
            if (now - g_last_burst_vib_ms > 5 * BURST_VIB_INTERVAL_MS) g_last_burst_vib_ms = now;
            int16_t ax, ay, az;
            const bool ok = mpu_read(ax, ay, az);      // D-176: nan when frozen/failed
            Serial.print('B');
            Serial.print(','); Serial.print(now - g_burst_start_ms);
            print_g(ok, ax); print_g(ok, ay); print_g(ok, az);
            Serial.println();
        }
    } else {
        // vibration stream — single MPU (D-17).  Legacy 6-field format kept for
        // PC-side compatibility: leg fields are zeros.
        if (now - g_last_vib_ms >= VIB_INTERVAL_MS) {
            // D-147: fixed 10 ms grid (was `= now`, so every late pass shifted
            // the grid and the average rate fell below 100 Hz); resync only
            // after a long stall so a gap is not back-filled with a burst.
            g_last_vib_ms += VIB_INTERVAL_MS;
            if (now - g_last_vib_ms > 5 * VIB_INTERVAL_MS) g_last_vib_ms = now;
            int16_t ax, ay, az;
            const bool ok = mpu_read(ax, ay, az);      // D-176: nan when frozen/failed
            // raw ADC counts → g (±2 g range = 16384 counts/g)
            Serial.print('V');
            Serial.print(",0.0000,0.0000,0.0000");          // former leg fields
            print_g(ok, ax); print_g(ok, ay); print_g(ok, az);
            Serial.println();
        }
    }

    // slow stream — D-174: paused for the 2 s burst (its TC reads + S line
    // blocked the loop 5–17 ms and punched holes in the 250 Hz grid). RPM
    // stays right: it is pulses over the real dt_ms of the next tick.
    if (!g_burst_active && now - g_last_slow_ms >= SLOW_INTERVAL_MS) {
        unsigned long dt_ms = now - g_last_slow_ms;
        g_last_slow_ms = now;

        // ── PZEM: D-147 non-blocking engine (pzem_service, every loop pass) ──
        // keeps the last good value of each register (D-21).
        float V = g_V, I = g_I, P = g_P, PF = g_PF, HZ = g_HZ;
        static unsigned long g_last_stats_ms = 0;
        if (now - g_last_stats_ms >= 10000UL) {          // D-147 diagnostics, 0.1 Hz
            g_last_stats_ms = now;
            Serial.print(F("# pzem_stats ok=")); Serial.print(g_pz_ok);
            Serial.print(F(" fail=")); Serial.print(g_pz_fail);
            Serial.print(F(" maxlat_ms=")); Serial.print(g_pz_maxlat);
            Serial.print(F(" loop_max_us=")); Serial.print(g_pass_max_us); g_pass_max_us = 0;
            Serial.print(F(" tc_rejects=")); Serial.print(g_tc_rejects[0]); Serial.print('/');
            Serial.print(g_tc_rejects[1]); Serial.print('/'); Serial.print(g_tc_rejects[2]);
            Serial.print(F(" tc_bus_busy=")); Serial.print(g_tc_bus_busy);
            Serial.print(F(" mpu_resets=")); Serial.println(g_mpu_resets);
        }

        // D-41 audit-fix #6: emit a one-shot marker AFTER the first tick
        // that produces a non-zero read of any register. Before that, the
        // slow stream reports all-zeros because pzem_service has not populated
        // the static holders yet — the app used to treat V=0 as "SSR off"
        // by coincidence. The marker gives the raw log a definitive
        // timestamp of when the PZEM first produced live data.
        static bool g_pzem_first_data_logged = false;
        if (!g_pzem_first_data_logged &&
            (V > 0.0f || I > 0.0f || P > 0.0f || HZ > 0.0f)) {
            Serial.println(F("# pzem_first_valid"));
            g_pzem_first_data_logged = true;
        }

        // RPM from hall pulses over dt_ms
        noInterrupts();
        unsigned long pulses  = g_hall_pulses - g_last_hall;
        g_last_hall = g_hall_pulses;
        // D-95: flow_delta / flow_total retired.
        unsigned long flow_total = 0;   // emitted as literal 0 for wire-compat
        (void)flow_total;               // silence unused warning if wire format changes
        interrupts();
        float RPM = (pulses * 60000.0f) / ((float) dt_ms * RPM_PULSES_PER_REV);

        // AUDIT-FIX #1 (D-41): do NOT substitute plausible-looking numbers for
        // failed sensor reads. Emit the raw NaN so the app can distinguish
        // "probe unplugged" from "actually 0 °C" or "actually 25 °C ambient".
        // Downstream: validator.py accepts NaN specifically for T/TAMB and
        // routes those samples to a "missing" state; median helpers filter NaN.
        // Previously (broken): 0.0 substituted for TC faults, 25.0 for DHT
        // fault → downstream heat calc + IEEE 112 R-correction consumed
        // fabricated values, hiding disconnected probes.
        // D-161: reading a MAX6675 (CS low) ABORTS its conversion, and a
        // conversion takes up to 0.22 s (datasheet 0.17–0.22 s). Reading at the
        // exact 200 ms slow tick (after the D-148/D-155 clock fixes) starved a
        // slow chip (CS8 returned 113–2046 °C). Read at most every 250 ms and
        // report the last completed reading.
        static float g_t1 = NAN, g_t2 = NAN, g_t3 = NAN; static unsigned long g_tc_ms = 0;
        if (g_tc_ms == 0 || now - g_tc_ms >= 250UL) {
            g_tc_ms = now ? now : 1;
            g_t1 = tc_read(PIN_TC1_CS, 0); g_t2 = tc_read(PIN_TC2_CS, 1); g_t3 = tc_read(PIN_TC3_CS, 2);
        }
        float T1 = g_t1, T2 = g_t2, T3 = g_t3;
        // D-157: a MAX6675 can only report 0…1023.75 °C (12-bit, 0.25 °C);
        // anything else (2046 °C seen with a loose probe/CS) is a fault → NaN.
        if (!(T1 >= 0.0f && T1 <= 1023.75f)) T1 = NAN;
        if (!(T2 >= 0.0f && T2 <= 1023.75f)) T2 = NAN;
        if (!(T3 >= 0.0f && T3 <= 1023.75f)) T3 = NAN;
        // D-155: DHT22 removed. Its library read 80 pulses with interrupts
        // OFF; with the faulty sensor that lost Timer0 ticks (millis ran
        // 2–15 % slow, so every stream rate drifted) and dropped serial bytes.
        // TAMB is sent as NaN (R3: not measured) for wire compatibility.
        float TAMB = NAN;

        // One-shot audit-trail markers on fail/recover TRANSITIONS. Prevents
        // log spam while giving the professor a timestamp of every sensor
        // dropout / recovery.
        static bool g_alert_t1 = false, g_alert_t2 = false, g_alert_t3 = false;
        if (isnan(T1)    != g_alert_t1)   { Serial.print(F("# ")); Serial.println(isnan(T1)    ? F("sensor_fail T1")    : F("sensor_recovered T1"));    g_alert_t1   = isnan(T1); }
        if (isnan(T2)    != g_alert_t2)   { Serial.print(F("# ")); Serial.println(isnan(T2)    ? F("sensor_fail T2")    : F("sensor_recovered T2"));    g_alert_t2   = isnan(T2); }
        if (isnan(T3)    != g_alert_t3)   { Serial.print(F("# ")); Serial.println(isnan(T3)    ? F("sensor_fail T3")    : F("sensor_recovered T3"));    g_alert_t3   = isnan(T3); }


        // D-95: FLOW computation retired. Emitted as literal 0 for wire-compat
        // during the transition; app.validator drops the field at parse.
        float FLOW = 0.0f;

        // INA226 (auto winding-R) — zeros if the operator hasn't wired it
        float v_ina = 0.0f;  float i_ina = 0.0f;
        if (g_ina226_ok) {
            ina226.readAndClearFlags();
            v_ina = ina226.getBusVoltage_V();      // V across winding
            i_ina = ina226.getCurrent_A();         // A through winding
            if (isnan(v_ina)) v_ina = 0.0f;
            if (isnan(i_ina)) i_ina = 0.0f;
        }

        Serial.print('S');
        Serial.print(','); Serial.print(V,   2);
        Serial.print(','); Serial.print(I,   3);
        Serial.print(','); Serial.print(P,   2);
        Serial.print(','); Serial.print(PF,  3);
        Serial.print(','); Serial.print(HZ,  2);
        Serial.print(','); Serial.print(RPM, 1);
        Serial.print(','); Serial.print(T1,  2);
        Serial.print(','); Serial.print(T2,  2);
        Serial.print(','); Serial.print(T3,  2);
        Serial.print(','); Serial.print(TAMB,2);
        Serial.print(F(",nan"));                       // SOUND: mic removed (D-148, R3: not measured)
        Serial.print(','); Serial.print(FLOW,2);
        Serial.print(','); Serial.print(flow_total);
        Serial.print(','); Serial.print(v_ina, 4);       // INA226 V (0 if not wired)
        Serial.print(','); Serial.println(i_ina, 4);     // INA226 I (0 if not wired)

        // D-112 per-field age line — emitted parallel to every S line so
        // the PC can compute genuine per-field synchronisation. Tag 'A'
        // for AGES. Fields: V_age_ms, I_age_ms, P_age_ms, PF_age_ms,
        // HZ_age_ms — each is millis since last successful read of that
        // PZEM register, or -1 if never-read. Other fields on the S line
        // (T1/T2/T3/TAMB) are read fresh in this same tick so their age
        // is effectively 0; not emitted here to keep the line short.
        unsigned long t_age = millis();               // D-147: after every stamp
        Serial.print('A');
        Serial.print(','); Serial.print(pzem_age_ms(g_pzem_v_ok_ms,  t_age));
        Serial.print(','); Serial.print(pzem_age_ms(g_pzem_i_ok_ms,  t_age));
        Serial.print(','); Serial.print(pzem_age_ms(g_pzem_p_ok_ms,  t_age));
        Serial.print(','); Serial.print(pzem_age_ms(g_pzem_pf_ok_ms, t_age));
        Serial.print(','); Serial.println(pzem_age_ms(g_pzem_hz_ok_ms, t_age));
    }
}
