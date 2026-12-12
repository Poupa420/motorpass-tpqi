"""D-199: record the motor-specific reference a rewound motor is judged against.

  From another motor folder tested on this rig (same unit before rewind, or a
  new unit of the same model):
    "$PY" scripts/set_tpqi_reference.py <rewound_dir> --from <reference_dir> \
          --source pre_rewind_same_unit|new_same_model_unit

  From OEM data:
    "$PY" scripts/set_tpqi_reference.py <rewound_dir> --source oem_datasheet \
          --r20 2.10 --p-cfw 180 --v 230 --eta 0.74 --note "GAMAK datasheet rev 3"

Writes <rewound_dir>/tpqi_reference.json (an existing file is kept as
tpqi_reference.prev.json, R7). Re-open the motor (or run scripts/recompute_d199.py)
to refresh tpqi_v2.json.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import TPQI_V2_REFERENCE_FILE  # noqa: E402
from app.tpqi_v2 import REFERENCE_SOURCES, Reference, reference_from_folder  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rewound_dir", type=Path)
    ap.add_argument("--source", required=True, choices=REFERENCE_SOURCES)
    ap.add_argument("--from", dest="from_dir", type=Path)
    ap.add_argument("--r20", type=float); ap.add_argument("--p-cfw", type=float)
    ap.add_argument("--v", type=float); ap.add_argument("--u-p-cfw", type=float)
    ap.add_argument("--eta", type=float); ap.add_argument("--note", default="")
    a = ap.parse_args(argv)
    if a.from_dir:
        ref = reference_from_folder(a.from_dir, a.source, a.note)
    else:
        if a.r20 is None or a.p_cfw is None:
            ap.error("--r20 and --p-cfw are required without --from")
        ref = Reference(a.source, r20_ohm=a.r20, p_cfw_w=a.p_cfw, v_v=a.v, u_p_cfw_w=a.u_p_cfw,
                        eta=a.eta, note=a.note)
    out = a.rewound_dir / TPQI_V2_REFERENCE_FILE
    if out.exists():
        shutil.copy2(out, out.with_name("tpqi_reference.prev.json"))
    out.write_text(json.dumps(asdict(ref), indent=2))
    print(f"wrote {out}: {asdict(ref)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
