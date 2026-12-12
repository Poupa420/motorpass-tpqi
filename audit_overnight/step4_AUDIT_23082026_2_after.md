# Session audit — 23082026#2

Generated 2026-10-24T03:14:13+03:00 by `scripts/session_audit.py` (D-117). Re-derives each checked number from the black-box raw log with its own code; imports only scoring constants from `app/config.py`.

**Overall: FAIL** — 14 PASS · 6 FAIL · 4 INSUFFICIENT DATA

Black box: 20260823.csv (43051 rows, no ages (pre-D-112))

App calibration for derived outputs: summary.json calibration dated 2026-07-25T16:46:01+03:00

| # | Check | Verdict | Summary |
|---|---|---|---|
| 1 | Schema: black box 20260823.csv | **PASS** | 43051 rows, 11 columns valid |
| 2 | Schema: raw_coldstart.csv | **PASS** | 6783 rows, 8 columns valid |
| 3 | Schema: raw_noload.csv | **PASS** | 296 rows, 9 columns valid |
| 4 | Schema: raw_operational.csv | **PASS** | 1185 rows, 8 columns valid |
| 5 | Schema: raw_cycling.csv | **PASS** | 840 rows, 9 columns valid |
| 6 | Rows & timestamps: raw_coldstart.csv | **FAIL** | 6783 rows · 3 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 564.881 s |
| 7 | Rows & timestamps: raw_noload.csv | **PASS** | 296 rows · 1 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 0.002 s |
| 8 | Rows & timestamps: raw_operational.csv | **PASS** | 1185 rows · 1 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 0.027 s |
| 9 | Rows & timestamps: raw_cycling.csv | **FAIL** | 840 rows · 6 segment(s) · 420 duplicate · 0 with no black-box source · 0 black-box samples missing · 2 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 0.001 s |
| 10 | Per-field ages / held channels | **FAIL** | held-run analysis on 2607 energised rows (no ages recorded) |
| 11 | Calibration applied: raw_coldstart.csv | **PASS** | every row = ct_20260725_1646.json |
| 12 | Calibration applied: raw_noload.csv | **PASS** | every row = ct_20260725_1646.json |
| 13 | Calibration applied: raw_operational.csv | **PASS** | every row = ct_20260725_1646.json |
| 14 | Calibration applied: raw_cycling.csv | **PASS** | every row = ct_20260725_1646.json |
| 15 | No-load steady flag sanity | **FAIL** | 9 rows flagged 'steady' while the current is 0 A |
| 16 | Recompute: I_NL | **INSUFFICIENT DATA** | audit: live-capture window 6.5409 A · all-steady median 9.2674 A (black-box I_raw × summary.json calibration dated 2026-07-25T16:46:01+03:00) |
| 17 | Recompute: cold-start PF @5 s | **PASS** | app 0.35 vs audit per segment [0.35] |
| 18 | Recompute: TPQI | **INSUFFICIENT DATA** | nameplate I_rated = 0 — TPQI cannot be formed (D-106) |
| 19 | Recompute: heating_noload.json | **PASS** | ΔT = last − first row per probe, slope = ΔT / minutes |
| 20 | Recompute: heating_operational.json | **PASS** | ΔT = last − first row per probe, slope = ΔT / minutes |
| 21 | Recompute: waste_loaded.json | **FAIL** | EQ-09 / EQ-12 chain re-derived from raw |
| 22 | Clamp reference readings vs PZEM | **INSUFFICIENT DATA** | no reference_readings.csv — nothing independent ties this motor's PZEM current to ground truth (R8: absence is not agreement) |
| 23 | Physics bounds | **FAIL** | 5 of 9 bounds violated |
| 24 | Coverage: app numbers independently recomputed | **INSUFFICIENT DATA** | 29 of 129 numeric outputs recomputed from raw; the rest are NOT verified by this audit |

## Evidence

### 1. Schema: black box 20260823.csv — PASS

43051 rows, 11 columns valid


### 2. Schema: raw_coldstart.csv — PASS

6783 rows, 8 columns valid


### 3. Schema: raw_noload.csv — PASS

296 rows, 9 columns valid


### 4. Schema: raw_operational.csv — PASS

1185 rows, 8 columns valid


### 5. Schema: raw_cycling.csv — PASS

840 rows, 9 columns valid


### 6. Rows & timestamps: raw_coldstart.csv — FAIL

6783 rows · 3 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 564.881 s

- 5414 rows repeat the previous row's step time while the black-box clock advances — rows kept being recorded with the stopwatch stopped (step time frozen)
- segment rows 0–5546: starts 2026-08-23 17:33:25, 5547/5547 matched, clock drift 564.881 s
- segment rows 5547–6696: starts 2026-08-23 17:45:05, 1150/1150 matched, clock drift 6.420 s
- segment rows 6697–6782: starts 2026-08-23 17:55:59, 86/86 matched, clock drift 4.209 s

### 7. Rows & timestamps: raw_noload.csv — PASS

296 rows · 1 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 0.002 s

- segment rows 0–295: starts 2026-08-23 17:58:15, 296/296 matched, clock drift 0.002 s

### 8. Rows & timestamps: raw_operational.csv — PASS

1185 rows · 1 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 0.027 s

- segment rows 0–1184: starts 2026-08-23 18:01:10, 1185/1185 matched, clock drift 0.027 s

### 9. Rows & timestamps: raw_cycling.csv — FAIL

840 rows · 6 segment(s) · 420 duplicate · 0 with no black-box source · 0 black-box samples missing · 2 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 0.001 s

- segment rows 0–142: starts 2026-08-23 18:17:17, 143/143 matched, clock drift 0.001 s
- segment rows 143–287: starts 2026-08-23 18:18:18, 145/145 matched, clock drift 0.001 s
- segment rows 288–419: starts 2026-08-23 18:19:19, 132/132 matched, clock drift 0.001 s
- segment rows 420–562: starts 2026-08-23 18:17:17, 143/143 matched, clock drift 0.001 s
- segment rows 563–707: starts 2026-08-23 18:18:18, 145/145 matched, clock drift 0.001 s
- segment rows 708–839: starts 2026-08-23 18:19:19, 132/132 matched, clock drift 0.001 s
- stream gap 1.1 s at 18:19:47
- stream gap 1.1 s at 18:19:47

### 10. Per-field ages / held channels — FAIL

held-run analysis on 2607 energised rows (no ages recorded)

- V: longest identical run 37.3 s, p95 9.8 s
- I_raw: longest identical run 14.1 s, p95 9.5 s
- P: longest identical run 16.1 s, p95 8.1 s
- PF: longest identical run 151.0 s, p95 20.3 s (not judged: legitimately steady at this resolution)
- HZ: longest identical run 239.4 s, p95 28.5 s (not judged: legitimately steady at this resolution)
- Pre-D-112 capture: no per-field ages. A long identical run means held OR genuinely steady — indistinguishable from data alone (D-114 Lock 1).

### 11. Calibration applied: raw_coldstart.csv — PASS

every row = ct_20260725_1646.json

- ct_20260725_1646.json: 746 rows, 2026-08-23T17:24:36 → 2026-08-23T17:56:12
- 6037 zero-current rows (neutral) · 0 rows reproduced by NO known calibration · 0 rows where P disagrees with the I calibration
- Capture calibration NOT recorded (pre-D-116): inferred row by row

### 12. Calibration applied: raw_noload.csv — PASS

every row = ct_20260725_1646.json

- ct_20260725_1646.json: 287 rows, 2026-08-23T17:58:17 → 2026-08-23T17:59:15
- 9 zero-current rows (neutral) · 0 rows reproduced by NO known calibration · 0 rows where P disagrees with the I calibration
- Capture calibration NOT recorded (pre-D-116): inferred row by row

### 13. Calibration applied: raw_operational.csv — PASS

every row = ct_20260725_1646.json

- ct_20260725_1646.json: 1181 rows, 2026-08-23T18:01:10 → 2026-08-23T18:05:10
- 4 zero-current rows (neutral) · 0 rows reproduced by NO known calibration · 0 rows where P disagrees with the I calibration
- Capture calibration NOT recorded (pre-D-116): inferred row by row

### 14. Calibration applied: raw_cycling.csv — PASS

every row = ct_20260725_1646.json

- ct_20260725_1646.json: 786 rows, 2026-08-23T18:17:19 → 2026-08-23T18:19:49
- 54 zero-current rows (neutral) · 0 rows reproduced by NO known calibration · 0 rows where P disagrees with the I calibration
- Capture calibration NOT recorded (pre-D-116): inferred row by row

### 15. No-load steady flag sanity — FAIL

9 rows flagged 'steady' while the current is 0 A

- the steady detector accepted a pre-onset zero window; a live capture there stores I_NL = 0

### 16. Recompute: I_NL — INSUFFICIENT DATA

audit: live-capture window 6.5409 A · all-steady median 9.2674 A (black-box I_raw × summary.json calibration dated 2026-07-25T16:46:01+03:00)

- app: no tpqi.json inputs.I_NL_A to compare

### 17. Recompute: cold-start PF @5 s — PASS

app 0.35 vs audit per segment [0.35]

- segment rows 0–5546: current never reached 0.3 A — no capture
- segment rows 5547–6696: current never reached 0.3 A — no capture
- segment rows 6697–6782: PF 0.35 at 4.94 s after onset
- D-114 caveat: ±1 s SSR-to-current timing is unfixable in software; PF@5 s is not defensible on pre-D-112 data.

### 18. Recompute: TPQI — INSUFFICIENT DATA

nameplate I_rated = 0 — TPQI cannot be formed (D-106)


### 19. Recompute: heating_noload.json — PASS

ΔT = last − first row per probe, slope = ΔT / minutes

- last segment rows 0–295 (296 rows)
- dT_t1_c: app -0.25 · audit -0.250 ✓
- slope_t1_c_per_min: app -0.251 · audit -0.251 ✓
- dT_t2_c: app 0.75 · audit 0.750 ✓
- slope_t2_c_per_min: app 0.752 · audit 0.752 ✓
- dT_t3_c: app 1.5 · audit 1.500 ✓
- slope_t3_c_per_min: app 1.503 · audit 1.503 ✓
- duration_s: app 59.87 · audit 59.87 ✓

### 20. Recompute: heating_operational.json — PASS

ΔT = last − first row per probe, slope = ΔT / minutes

- last segment rows 0–1184 (1185 rows)
- dT_t1_c: app -1.25 · audit -1.250 ✓
- slope_t1_c_per_min: app -0.312 · audit -0.312 ✓
- dT_t2_c: app 2.0 · audit 2.000 ✓
- slope_t2_c_per_min: app 0.5 · audit 0.500 ✓
- dT_t3_c: app 9.75 · audit 9.750 ✓
- slope_t3_c_per_min: app 2.436 · audit 2.436 ✓
- duration_s: app 240.16 · audit 240.16 ✓

### 21. Recompute: waste_loaded.json — FAIL

EQ-09 / EQ-12 chain re-derived from raw

- tail 25 rows of the last operational segment; I/P re-derived from black-box raw × summary.json calibration dated 2026-07-25T16:46:01+03:00
- v_v: app 229.9 · audit 229.9 ✓
- i_a: app 9.52 · audit 9.52 ✓
- pf: app 0.37 · audit 0.37 ✓
- input_power_w: app 799.4 · audit 799.4 ✓
- apparent_va: app 2188.7 · audit 2189 ✓
- t_hot_c: app 50.8 · audit 50.75 ✓
- r_hot_ohm: app 2.8021 · audit 2.802 ✓
- copper_loss_w: app 254.0 · audit 254 ✓
- constant_loss_w: app 755.1 · audit 755.1 ✓
- total_loss_w: app 799.4 · audit 1009 ✗
- efficiency: app 0.0 · audit not computable ✗
- wasted_kwh_per_year: app 719.4 · audit not computable ✗
- app clamped total loss to the input (799.4 W) and stored η = 0.0 — pre-D-142 min() clamp; the balance is impossible

### 22. Clamp reference readings vs PZEM — INSUFFICIENT DATA

no reference_readings.csv — nothing independent ties this motor's PZEM current to ground truth (R8: absence is not agreement)


### 23. Physics bounds — FAIL

5 of 9 bounds violated

- ✓ P ≤ V·I·(1+0.02) per energised row: 0 of 2607 rows violate (max P/(V·I) = 0.502); a violation means V, I and P on that row come from different instants
- ✓ PF ≤ 1 on every row: max PF 1.00
- ✗ copper + constant loss ≤ input power: 254.0 + 755.1 = 1009.1 W vs input 799.4 W (when violated the app clamps total loss to input → η = 0)
- ✓ R_hot > R_cold: 2.8021 Ω
- ✗ cycle 1: inrush ≥ steady current: inrush 0.0 A vs steady 9.588 A — 0.0 means NOT MEASURED stored as zero (R3)
- ✗ cycle 2: inrush ≥ steady current: inrush 0.0 A vs steady 9.521 A — 0.0 means NOT MEASURED stored as zero (R3)
- ✗ cycle 3: inrush ≥ steady current: inrush 0.0 A vs steady 9.68 A — 0.0 means NOT MEASURED stored as zero (R3)
- ✗ PI is a measured ratio: pi = 1.0 stored while both readings are at meter over-range — not a measurement (R3)
- ✓ PI = R10 / R1: 2000.0 / 2000.0

### 24. Coverage: app numbers independently recomputed — INSUFFICIENT DATA

29 of 129 numeric outputs recomputed from raw; the rest are NOT verified by this audit

- cycling_test.json: 0/28 numbers recomputed
- diagnostics.json: 0/11 numbers recomputed
- heating_noload.json: 7/20 numbers recomputed
- heating_operational.json: 7/20 numbers recomputed
- pi_test.json: 1/4 numbers recomputed
- summary.json: 2/29 numbers recomputed
- waste_loaded.json: 12/17 numbers recomputed
