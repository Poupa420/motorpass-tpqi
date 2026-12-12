# MotorPass station rev C (pointer)

The station hardware redesign of 2026-12-07/08 lives outside this repository, next to the other product deliverables:

`../PRODUCT_SYSTEM_2026-12-03/REV_C_INDUSTRIAL_2026-12-07/00_README.md`

| Item | Detail |
|---|---|
| Contents | FreeCAD assemblies, 17 drawing sheets, BOM and costing (North Cyprus first), CalculiX re-analysis, renders, safety review, commissioning checklist |
| Logged in | `project_context/DEVIATIONS_LOG.md` D-235 |
| Effect on this repository | None. The software in this repository is unchanged by rev C |

**Physical interface the software relies on** (unchanged):
- Mega and PZEM on USB;
- 3 × MAX6675;
- MPU6050 on the DE-V pad;
- SSR switched by `M1`/`M0`.

**Additions in rev C:** the contactor, safety relay, E-stops and hood interlock. These sit in hardware **upstream** of the SSR and need no code change.
