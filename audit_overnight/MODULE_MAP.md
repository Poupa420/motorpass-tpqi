# Module map + risk ranking (overnight audit Step 1)

Source: graphify AST graph (`graphify update . --no-cluster`, 2,996 nodes / 6,970 edges) + pytest branch coverage. Risk = category weight×10 + importers×2 (≤10) + size (≤10) + uncovered/10.

| rank | module | category | LOC | imported by | inbound calls | branch-cov % | risk |
|---:|---|---|---:|---:|---:|---:|---:|
| 1 | `app/ui/test_screen.py` | capture/saved-outputs | 2424 | 1 | 2 | 27 | 109 |
| 2 | `app/relay_control.py` | serial/data-in | 59 | 1 | 3 | 32 | 109 |
| 3 | `app/validator.py` | serial/data-in | 220 | 3 | 1 | 99 | 107 |
| 4 | `app/storage.py` | capture/saved-outputs | 257 | 6 | 27 | 80 | 105 |
| 5 | `app/main.py` | capture/saved-outputs | 1146 | 0 | 0 | 7 | 104 |
| 6 | `app/serial_io.py` | serial/data-in | 292 | 1 | 6 | 97 | 103 |
| 7 | `app/raw_logger.py` | serial/data-in | 175 | 1 | 5 | 95 | 102 |
| 8 | `app/corrections.py` | calibration/audit (new) | 242 | 4 | 11 | 94 | 100 |
| 9 | `app/tpqi.py` | equations/scoring | 434 | 8 | 25 | 88 | 99 |
| 10 | `app/session_cache.py` | capture/saved-outputs | 56 | 2 | 6 | 54 | 99 |
| 11 | `app/calibration.py` | calibration/audit (new) | 76 | 1 | 3 | 42 | 98 |
| 12 | `scripts/session_audit.py` | calibration/audit (new) | 786 | 0 | 0 | 62 | 97 |
| 13 | `app/state_machine.py` | capture/saved-outputs | 399 | 1 | 33 | 69 | 96 |
| 14 | `scripts/hardware_smoke_test.py` | calibration/audit (new) | 292 | 0 | 0 | 57 | 95 |
| 15 | `app/ui/calibration_dialog.py` | calibration/audit (new) | 180 | 1 | 2 | 88 | 93 |
| 16 | `app/partial_test.py` | capture/saved-outputs | 189 | 1 | 3 | 90 | 93 |
| 17 | `app/abort_reconstruction.py` | capture/saved-outputs | 166 | 0 | 0 | 71 | 93 |
| 18 | `app/thermal_probes.py` | equations/scoring | 50 | 0 | 0 | 0 | 90 |
| 19 | `app/vibration_metrics.py` | equations/scoring | 277 | 3 | 2 | 83 | 89 |
| 20 | `app/uncertainty.py` | equations/scoring | 649 | 2 | 3 | 91 | 88 |
| 21 | `app/pump_condition.py` | equations/scoring | 198 | 3 | 4 | 85 | 88 |
| 22 | `app/motor_class_lookups.py` | equations/scoring | 517 | 2 | 2 | 87 | 87 |
| 23 | `app/thermal_correction.py` | equations/scoring | 108 | 2 | 2 | 67 | 87 |
| 24 | `app/fft_vibration.py` | equations/scoring | 209 | 2 | 2 | 84 | 87 |
| 25 | `app/pi_test.py` | equations/scoring | 186 | 3 | 7 | 98 | 86 |
| 26 | `app/installation_test.py` | equations/scoring | 137 | 3 | 6 | 98 | 86 |
| 27 | `app/power_analysis.py` | equations/scoring | 396 | 2 | 3 | 89 | 86 |
| 28 | `app/thermal_dynamics.py` | equations/scoring | 257 | 1 | 2 | 74 | 86 |
| 29 | `app/cycling_test.py` | equations/scoring | 248 | 2 | 5 | 94 | 86 |
| 30 | `app/sub_study_d.py` | equations/scoring | 276 | 1 | 3 | 79 | 85 |
| 31 | `app/burst_analysis.py` | equations/scoring | 188 | 1 | 1 | 73 | 85 |
| 32 | `app/noload_sweep.py` | equations/scoring | 194 | 1 | 1 | 75 | 84 |
| 33 | `app/sub_b_efficiency.py` | equations/scoring | 99 | 2 | 4 | 97 | 84 |
| 34 | `app/thermal_attribution.py` | equations/scoring | 151 | 1 | 1 | 78 | 84 |
| 35 | `app/thermal_gate.py` | equations/scoring | 126 | 2 | 7 | 99 | 84 |
| 36 | `app/heating_reference.py` | equations/scoring | 175 | 1 | 1 | 100 | 82 |
| 37 | `app/residential_impact.py` | equations/scoring | 241 | 0 | 0 | 96 | 81 |
| 38 | `app/diagnostics.py` | verdicts/reports | 1163 | 4 | 4 | 86 | 74 |
| 39 | `scripts/d114_time_consistent_replay.py` | verdicts/reports | 742 | 0 | 0 | 0 | 73 |
| 40 | `app/equation_register.py` | verdicts/reports | 1754 | 1 | 2 | 95 | 70 |
| 41 | `scripts/mark_aliased_vibration.py` | verdicts/reports | 63 | 0 | 0 | 0 | 70 |
| 42 | `app/historical_replay.py` | verdicts/reports | 361 | 2 | 5 | 83 | 67 |
| 43 | `app/methodology.py` | verdicts/reports | 144 | 2 | 3 | 75 | 66 |
| 44 | `app/data_integrity.py` | verdicts/reports | 488 | 1 | 1 | 78 | 66 |
| 45 | `app/inspection.py` | verdicts/reports | 216 | 2 | 2 | 95 | 65 |
| 46 | `app/equation_summary_page.py` | verdicts/reports | 249 | 2 | 2 | 96 | 65 |
| 47 | `app/bayes_diagnostics.py` | verdicts/reports | 218 | 1 | 1 | 81 | 65 |
| 48 | `app/cross_validation.py` | verdicts/reports | 183 | 1 | 2 | 83 | 64 |
| 49 | `app/inspection_crosscheck.py` | verdicts/reports | 201 | 1 | 1 | 95 | 63 |
| 50 | `app/certification_gate.py` | verdicts/reports | 114 | 1 | 1 | 88 | 63 |
| 51 | `app/ml_readiness.py` | verdicts/reports | 130 | 0 | 0 | 87 | 61 |
| 52 | `app/config.py` | UI/other | 583 | 32 | 0 | 100 | 42 |
| 53 | `app/ui/diagnostics_tab.py` | UI/other | 342 | 1 | 2 | 23 | 31 |
| 54 | `app/ui/nameplate.py` | UI/other | 407 | 1 | 2 | 50 | 29 |
| 55 | `app/ui/review.py` | UI/other | 315 | 1 | 1 | 46 | 28 |
| 56 | `app/ui/cooling_wizard.py` | UI/other | 621 | 1 | 2 | 68 | 28 |
| 57 | `app/__init__.py` | UI/other | 2 | 4 | 0 | 100 | 28 |
| 58 | `app/ui/widgets.py` | UI/other | 314 | 2 | 95 | 70 | 28 |
| 59 | `app/ui/motor_id.py` | UI/other | 230 | 1 | 1 | 60 | 27 |
| 60 | `app/ui/welcome.py` | UI/other | 268 | 1 | 1 | 61 | 27 |
| 61 | `app/ui/pump_dialog.py` | UI/other | 165 | 1 | 1 | 59 | 26 |
| 62 | `app/ui/noload_sweep_wizard.py` | UI/other | 294 | 1 | 1 | 70 | 26 |
| 63 | `app/logging_setup.py` | UI/other | 184 | 1 | 1 | 66 | 25 |
| 64 | `app/ui/inspection_dialog.py` | UI/other | 171 | 1 | 1 | 81 | 24 |
| 65 | `app/ui/liveness_bar.py` | UI/other | 262 | 1 | 5 | 92 | 24 |
| 66 | `app/ui/__init__.py` | UI/other | 1 | 0 | 0 | 100 | 20 |

## Import edges (module → modules it imports)

- `app/bayes_diagnostics.py` → `app/diagnostics.py`
- `app/calibration.py` → `app/config.py`, `app/corrections.py`
- `app/corrections.py` → `app/config.py`
- `app/cycling_test.py` → `app/config.py`
- `app/diagnostics.py` → `app/config.py`, `app/installation_test.py`
- `app/equation_register.py` → `app/config.py`, `app/cycling_test.py`, `app/fft_vibration.py`, `app/installation_test.py`, `app/pi_test.py`, `app/power_analysis.py`, `app/sub_b_efficiency.py`, `app/thermal_correction.py`, `app/tpqi.py`, `app/uncertainty.py`
- `app/equation_summary_page.py` → `app/equation_register.py`, `app/historical_replay.py`, `app/pi_test.py`, `app/pump_condition.py`, `app/thermal_correction.py`, `app/tpqi.py`
- `app/heating_reference.py` → `app/config.py`
- `app/historical_replay.py` → `app/tpqi.py`, `app/uncertainty.py`
- `app/inspection.py` → `app/config.py`
- `app/installation_test.py` → `app/config.py`
- `app/logging_setup.py` → `app/config.py`
- `app/main.py` → `app/__init__.py`, `app/calibration.py`, `app/config.py`, `app/corrections.py`, `app/cross_validation.py`, `app/data_integrity.py`, `app/diagnostics.py`, `app/equation_summary_page.py`, `app/historical_replay.py`, `app/inspection.py`, `app/inspection_crosscheck.py`, `app/logging_setup.py`, `app/motor_class_lookups.py`, `app/raw_logger.py`, `app/relay_control.py`, `app/serial_io.py`, `app/storage.py`, `app/ui/calibration_dialog.py`, `app/ui/cooling_wizard.py`, `app/ui/inspection_dialog.py`, `app/ui/liveness_bar.py`, `app/ui/motor_id.py`, `app/ui/nameplate.py`, `app/ui/noload_sweep_wizard.py`, `app/ui/pump_dialog.py`, `app/ui/review.py`, `app/ui/test_screen.py`, `app/ui/welcome.py`, `app/validator.py`
- `app/methodology.py` → `app/config.py`
- `app/ml_readiness.py` → `app/config.py`
- `app/partial_test.py` → `app/config.py`, `app/vibration_metrics.py`
- `app/pi_test.py` → `app/config.py`
- `app/power_analysis.py` → `app/config.py`, `app/tpqi.py`
- `app/pump_condition.py` → `app/config.py`
- `app/raw_logger.py` → `app/config.py`, `app/validator.py`
- `app/serial_io.py` → `app/config.py`
- `app/state_machine.py` → `app/config.py`, `app/thermal_gate.py`, `app/tpqi.py`
- `app/storage.py` → `app/config.py`
- `app/sub_b_efficiency.py` → `app/config.py`, `app/pump_condition.py`
- `app/sub_study_d.py` → `app/thermal_attribution.py`, `app/thermal_dynamics.py`
- `app/thermal_dynamics.py` → `app/motor_class_lookups.py`
- `app/thermal_gate.py` → `app/config.py`
- `app/tpqi.py` → `app/config.py`
- `app/ui/calibration_dialog.py` → `app/config.py`, `app/corrections.py`
- `app/ui/cooling_wizard.py` → `app/config.py`, `app/sub_study_d.py`, `app/vibration_metrics.py`
- `app/ui/diagnostics_tab.py` → `app/bayes_diagnostics.py`, `app/diagnostics.py`, `app/fft_vibration.py`
- `app/ui/inspection_dialog.py` → `app/inspection.py`
- `app/ui/motor_id.py` → `app/__init__.py`, `app/config.py`, `app/session_cache.py`, `app/storage.py`
- `app/ui/nameplate.py` → `app/__init__.py`, `app/config.py`, `app/session_cache.py`, `app/storage.py`, `app/tpqi.py`
- `app/ui/noload_sweep_wizard.py` → `app/config.py`, `app/noload_sweep.py`
- `app/ui/pump_dialog.py` → `app/pump_condition.py`
- `app/ui/review.py` → `app/certification_gate.py`, `app/storage.py`, `app/ui/diagnostics_tab.py`, `app/ui/widgets.py`
- `app/ui/test_screen.py` → `app/burst_analysis.py`, `app/config.py`, `app/corrections.py`, `app/cycling_test.py`, `app/diagnostics.py`, `app/equation_summary_page.py`, `app/heating_reference.py`, `app/installation_test.py`, `app/methodology.py`, `app/partial_test.py`, `app/pi_test.py`, `app/power_analysis.py`, `app/state_machine.py`, `app/storage.py`, `app/sub_b_efficiency.py`, `app/thermal_gate.py`, `app/tpqi.py`, `app/ui/widgets.py`, `app/validator.py`
- `app/ui/welcome.py` → `app/__init__.py`, `app/config.py`, `app/methodology.py`, `app/storage.py`
- `app/uncertainty.py` → `app/tpqi.py`
- `app/validator.py` → `app/config.py`
- `scripts/mark_aliased_vibration.py` → `app/vibration_metrics.py`
- `scripts/session_audit.py` → `app/config.py`
