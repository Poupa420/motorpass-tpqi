# Session audit — 24072026#1

Generated 2026-10-24T03:14:10+03:00 by `scripts/session_audit.py` (D-117). Re-derives each checked number from the black-box raw log with its own code; imports only scoring constants from `app/config.py`.

**Overall: FAIL** — 17 PASS · 8 FAIL · 2 INSUFFICIENT DATA

Black box: 20260724.csv.gz (47520 rows, no ages (pre-D-112)); 20260725.csv (29849 rows, no ages (pre-D-112)); 20260726.csv (19191 rows, no ages (pre-D-112)); 20260803.csv (0 rows — EMPTY, no ages (pre-D-112)); 20260805.csv (0 rows — EMPTY, no ages (pre-D-112))

App calibration for derived outputs: summary.json calibration dated 2026-07-25T16:46:01+03:00

| # | Check | Verdict | Summary |
|---|---|---|---|
| 1 | Schema: black box 20260724.csv.gz | **PASS** | 47520 rows, 11 columns valid |
| 2 | Schema: black box 20260725.csv | **PASS** | 29849 rows, 11 columns valid |
| 3 | Schema: black box 20260726.csv | **PASS** | 19191 rows, 11 columns valid |
| 4 | Schema: black box 20260803.csv | **PASS** | 0 rows, 11 columns valid |
| 5 | Schema: black box 20260805.csv | **PASS** | 0 rows, 11 columns valid |
| 6 | Schema: raw_coldstart.csv | **PASS** | 24054 rows, 8 columns valid |
| 7 | Schema: raw_noload.csv | **PASS** | 1459 rows, 9 columns valid |
| 8 | Schema: raw_operational.csv | **PASS** | 175810 rows, 8 columns valid |
| 9 | Schema: raw_cycling.csv | **PASS** | 896 rows, 9 columns valid |
| 10 | Rows & timestamps: raw_coldstart.csv | **FAIL** | 24054 rows · 1 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 2439.462 s |
| 11 | Rows & timestamps: raw_noload.csv | **PASS** | 1459 rows · 1 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 0.027 s |
| 12 | Rows & timestamps: raw_operational.csv | **FAIL** | 175810 rows · 139 segment(s) · 172938 duplicate · 0 with no black-box source · 2196 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 3.540 s |
| 13 | Rows & timestamps: raw_cycling.csv | **PASS** | 896 rows · 6 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 0.002 s |
| 14 | Per-field ages / held channels | **FAIL** | held-run analysis on 4368 energised rows (no ages recorded) |
| 15 | Calibration applied: raw_coldstart.csv | **PASS** | every row = default N=8 a=1 b=0 |
| 16 | Calibration applied: raw_noload.csv | **PASS** | every row = default N=8 a=1 b=0 |
| 17 | Calibration applied: raw_operational.csv | **FAIL** | MIXED: 2 calibrations in one file |
| 18 | Calibration applied: raw_cycling.csv | **FAIL** | MIXED: 2 calibrations in one file |
| 19 | No-load steady flag sanity | **FAIL** | 11 rows flagged 'steady' while the current is 0 A |
| 20 | Recompute: I_NL | **PASS** | audit: live-capture window 9.0120 A · all-steady median 8.8932 A (black-box I_raw × summary.json calibration dated 2026-07-25T16:46:01+03:00) |
| 21 | Recompute: cold-start PF @5 s | **PASS** | app 0.23 vs audit per segment [0.23] |
| 22 | Recompute: TPQI | **PASS** | end-to-end from raw: TPQI 70.0 MED |
| 23 | Recompute: heating_operational.json | **PASS** | ΔT = last − first row per probe, slope = ΔT / minutes |
| 24 | Recompute: waste_loaded.json | **FAIL** | EQ-09 / EQ-12 chain re-derived from raw |
| 25 | Clamp reference readings vs PZEM | **INSUFFICIENT DATA** | no reference_readings.csv — nothing independent ties this motor's PZEM current to ground truth (R8: absence is not agreement) |
| 26 | Physics bounds | **FAIL** | 6 of 10 bounds violated |
| 27 | Coverage: app numbers independently recomputed | **INSUFFICIENT DATA** | 38 of 258 numeric outputs recomputed from raw; the rest are NOT verified by this audit |

## Evidence

### 1. Schema: black box 20260724.csv.gz — PASS

47520 rows, 11 columns valid


### 2. Schema: black box 20260725.csv — PASS

29849 rows, 11 columns valid


### 3. Schema: black box 20260726.csv — PASS

19191 rows, 11 columns valid


### 4. Schema: black box 20260803.csv — PASS

0 rows, 11 columns valid


### 5. Schema: black box 20260805.csv — PASS

0 rows, 11 columns valid


### 6. Schema: raw_coldstart.csv — PASS

24054 rows, 8 columns valid


### 7. Schema: raw_noload.csv — PASS

1459 rows, 9 columns valid


### 8. Schema: raw_operational.csv — PASS

175810 rows, 8 columns valid


### 9. Schema: raw_cycling.csv — PASS

896 rows, 9 columns valid


### 10. Rows & timestamps: raw_coldstart.csv — FAIL

24054 rows · 1 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 2439.462 s

- 24023 rows repeat the previous row's step time while the black-box clock advances — rows kept being recorded with the stopwatch stopped (step time frozen)
- segment rows 0–24053: starts 2026-07-24 15:35:31, 24054/24054 matched, clock drift 2439.462 s

### 11. Rows & timestamps: raw_noload.csv — PASS

1459 rows · 1 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 0.027 s

- segment rows 0–1458: starts 2026-07-24 16:18:38, 1459/1459 matched, clock drift 0.027 s

### 12. Rows & timestamps: raw_operational.csv — FAIL

175810 rows · 139 segment(s) · 172938 duplicate · 0 with no black-box source · 2196 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 3.540 s

- segment rows 0–53: starts 2026-07-24 16:24:11, 54/54 matched, clock drift 0.001 s
- segment rows 54–87: starts 2026-07-25 16:33:47, 34/34 matched, clock drift 0.001 s
- segment rows 88–147: starts 2026-07-25 16:33:47, 60/60 matched, clock drift 0.001 s
- segment rows 148–239: starts 2026-07-25 16:33:47, 92/92 matched, clock drift 3.540 s
- segment rows 240–336: starts 2026-07-25 16:33:47, 97/97 matched, clock drift 3.540 s
- segment rows 337–474: starts 2026-07-25 16:33:47, 138/138 matched, clock drift 3.540 s
- segment rows 475–1167: starts 2026-07-25 16:37:21, 693/693 matched, clock drift 0.027 s
- segment rows 1168–1868: starts 2026-07-25 16:37:21, 701/701 matched, clock drift 0.027 s
- segment rows 1869–2579: starts 2026-07-25 16:37:21, 711/711 matched, clock drift 0.027 s
- segment rows 2580–3305: starts 2026-07-25 16:37:21, 726/726 matched, clock drift 0.027 s
- segment rows 3306–4487: starts 2026-07-25 16:37:21, 1182/1182 matched, clock drift 0.027 s
- segment rows 4488–5671: starts 2026-07-25 16:37:21, 1184/1184 matched, clock drift 0.027 s
- … 127 more segments

### 13. Rows & timestamps: raw_cycling.csv — PASS

896 rows · 6 segment(s) · 0 duplicate · 0 with no black-box source · 0 black-box samples missing · 0 stream gaps > 1.0 s · 0 app/reader restarts (millis reset) · max clock drift 0.002 s

- segment rows 0–148: starts 2026-07-25 14:49:37, 149/149 matched, clock drift 0.001 s
- segment rows 149–296: starts 2026-07-25 14:50:38, 148/148 matched, clock drift 0.001 s
- segment rows 297–446: starts 2026-07-25 14:51:38, 150/150 matched, clock drift 0.001 s
- segment rows 447–594: starts 2026-07-25 16:57:52, 148/148 matched, clock drift 0.001 s
- segment rows 595–745: starts 2026-07-25 16:58:52, 151/151 matched, clock drift 0.001 s
- segment rows 746–895: starts 2026-07-25 16:59:53, 150/150 matched, clock drift 0.002 s

### 14. Per-field ages / held channels — FAIL

held-run analysis on 4368 energised rows (no ages recorded)

- V: longest identical run 17.1 s, p95 7.9 s
- I_raw: longest identical run 14.0 s, p95 5.9 s
- P: longest identical run 14.1 s, p95 6.9 s
- PF: longest identical run 157.0 s, p95 30.3 s (not judged: legitimately steady at this resolution)
- HZ: longest identical run 293.6 s, p95 218.3 s (not judged: legitimately steady at this resolution)
- Pre-D-112 capture: no per-field ages. A long identical run means held OR genuinely steady — indistinguishable from data alone (D-114 Lock 1).

### 15. Calibration applied: raw_coldstart.csv — PASS

every row = default N=8 a=1 b=0

- default N=8 a=1 b=0: 234 rows, 2026-07-24T14:55:08 → 2026-07-24T16:16:11
- 23820 zero-current rows (neutral) · 0 rows reproduced by NO known calibration · 0 rows where P disagrees with the I calibration
- Capture calibration NOT recorded (pre-D-116): inferred row by row

### 16. Calibration applied: raw_noload.csv — PASS

every row = default N=8 a=1 b=0

- default N=8 a=1 b=0: 1448 rows, 2026-07-24T16:18:40 → 2026-07-24T16:23:34
- 11 zero-current rows (neutral) · 0 rows reproduced by NO known calibration · 0 rows where P disagrees with the I calibration
- Capture calibration NOT recorded (pre-D-116): inferred row by row

### 17. Calibration applied: raw_operational.csv — FAIL

MIXED: 2 calibrations in one file

- default N=8 a=1 b=0: 92310 rows, 2026-07-24T16:24:18 → 2026-07-25T16:39:49
- ct_20260725_1646.json: 1179 rows, 2026-07-25T16:50:05 → 2026-07-25T16:54:04
- 82321 zero-current rows (neutral) · 0 rows reproduced by NO known calibration · 0 rows where P disagrees with the I calibration
- Capture calibration NOT recorded (pre-D-116): inferred row by row

### 18. Calibration applied: raw_cycling.csv — FAIL

MIXED: 2 calibrations in one file

- default N=8 a=1 b=0: 329 rows, 2026-07-25T14:49:56 → 2026-07-25T14:52:08
- ct_20260725_1646.json: 407 rows, 2026-07-25T16:57:53 → 2026-07-25T17:00:23
- 160 zero-current rows (neutral) · 0 rows reproduced by NO known calibration · 0 rows where P disagrees with the I calibration
- Capture calibration NOT recorded (pre-D-116): inferred row by row

### 19. No-load steady flag sanity — FAIL

11 rows flagged 'steady' while the current is 0 A

- the steady detector accepted a pre-onset zero window; a live capture there stores I_NL = 0

### 20. Recompute: I_NL — PASS

audit: live-capture window 9.0120 A · all-steady median 8.8932 A (black-box I_raw × summary.json calibration dated 2026-07-25T16:46:01+03:00)

- app tpqi.json I_NL_A = 8.8932 A → matches the all-steady median ✓

### 21. Recompute: cold-start PF @5 s — PASS

app 0.23 vs audit per segment [0.23]

- segment rows 0–24053: PF 0.23 at 4.72 s after onset
- D-114 caveat: ±1 s SSR-to-current timing is unfixable in software; PF@5 s is not defensible on pre-D-112 data.

### 22. Recompute: TPQI — PASS

end-to-end from raw: TPQI 70.0 MED

- R_ratio (raw_resistance.json / nameplate): app 1 · audit 1 ✓
- I_ratio (audit I_NL / nameplate I_rated): app 0.889 · audit 0.8893 ✓
- S_Ra: app 100 · audit 100 ✓
- S_Ic: app 0 · audit 0 ✓
- S_PF: app 100 · audit 100 ✓
- TPQI = 0.4·S_Ra + 0.3·S_Ic + 0.3·S_PF: app 70 · audit 70 ✓
- band: app MED · audit MED ✓

### 23. Recompute: heating_operational.json — PASS

ΔT = last − first row per probe, slope = ΔT / minutes

- last segment rows 174624–175809 (1186 rows)
- dT_t1_c: app -3.0 · audit -3.000 ✓
- slope_t1_c_per_min: app -0.749 · audit -0.749 ✓
- dT_t2_c: app -5.0 · audit -5.000 ✓
- slope_t2_c_per_min: app -1.248 · audit -1.248 ✓
- dT_t3_c: app 14.25 · audit 14.250 ✓
- slope_t3_c_per_min: app 3.558 · audit 3.558 ✓
- duration_s: app 240.34 · audit 240.34 ✓

### 24. Recompute: waste_loaded.json — FAIL

EQ-09 / EQ-12 chain re-derived from raw

- tail 25 rows of the last operational segment; I/P re-derived from black-box raw × summary.json calibration dated 2026-07-25T16:46:01+03:00
- v_v: app 230.4 · audit 230.4 ✓
- i_a: app 8.82 · audit 8.82 ✓
- pf: app 0.23 · audit 0.23 ✓
- input_power_w: app 467.4 · audit 458 ✗
- apparent_va: app 2032.2 · audit 2032 ✓
- t_hot_c: app 52.5 · audit 52.5 ✓
- r_hot_ohm: app 2.2555 · audit 2.255 ✓
- copper_loss_w: app 175.5 · audit 175.5 ✓
- constant_loss_w: app 524.1 · audit 464.4 ✗
- total_loss_w: app 467.4 · audit 639.8 ✗
- efficiency: app 0.0 · audit not computable ✗
- wasted_kwh_per_year: app 420.7 · audit not computable ✗
- app input_power_w = V·I·PF = 467.4 W (pre-D-41 definition), not the measured median P = 458.0 W
- app constant_loss_w = no-load CSV P as captured (524.1 W), not re-derived with the same calibration as the other outputs (464.4 W) — mixed calibration

### 25. Clamp reference readings vs PZEM — INSUFFICIENT DATA

no reference_readings.csv — nothing independent ties this motor's PZEM current to ground truth (R8: absence is not agreement)


### 26. Physics bounds — FAIL

6 of 10 bounds violated

- ✓ I_NL ≤ I_FL: 8.893 ≤ 10.0
- ✗ P ≤ V·I·(1+0.02) per energised row: 9 of 4368 rows violate (max P/(V·I) = 1.628); a violation means V, I and P on that row come from different instants
- ✓ PF ≤ 1 on every row: max PF 1.00
- ✗ copper + constant loss ≤ input power: 175.5 + 464.4 = 639.8 W vs input 458.0 W (when violated the app clamps total loss to input → η = 0)
- ✓ R_hot > R_cold: 2.2554 Ω
- ✗ cycle 1: inrush ≥ steady current: inrush 0.0 A vs steady 8.86 A — 0.0 means NOT MEASURED stored as zero (R3)
- ✗ cycle 2: inrush ≥ steady current: inrush 0.0 A vs steady 8.912 A — 0.0 means NOT MEASURED stored as zero (R3)
- ✗ cycle 3: inrush ≥ steady current: inrush 0.0 A vs steady 8.788 A — 0.0 means NOT MEASURED stored as zero (R3)
- ✗ PI is a measured ratio: pi = 1.0 stored while both readings are at meter over-range — not a measurement (R3)
- ✓ PI = R10 / R1: 2000.0 / 2000.0

### 27. Coverage: app numbers independently recomputed — INSUFFICIENT DATA

38 of 258 numeric outputs recomputed from raw; the rest are NOT verified by this audit

- cycling_test.json: 0/28 numbers recomputed
- diagnostics.json: 0/32 numbers recomputed
- heating_operational.json: 7/19 numbers recomputed
- installation_test.json: 0/13 numbers recomputed
- pi_test.json: 1/4 numbers recomputed
- summary.json: 10/116 numbers recomputed
- tpqi.json: 8/29 numbers recomputed
- waste_loaded.json: 12/17 numbers recomputed
