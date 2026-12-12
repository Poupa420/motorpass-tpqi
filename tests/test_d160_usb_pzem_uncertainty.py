"""D-160: motors recorded with the USB PZEM use its measured staleness
(median row age 0.75 s) instead of the D-111 Mega-era 20 s PF row age.
Archived (Mega) motors keep the old model unchanged."""
from math import sqrt

from app.uncertainty import (
    PF_DRIFT_RATE_MEDIAN_PF_PER_S,
    PF_ROW_AGE_MEDIAN_S,
    USB_ROW_AGE_MEDIAN_S,
    propagate_tpqi_uncertainty,
    u_pf_pzem,
)


def test_pf_staleness_term_uses_the_given_age():
    pf = 0.3
    inst = 0.01 * pf + 0.01        # D-166 manual §1.4.2/§1.4.3
    r = PF_DRIFT_RATE_MEDIAN_PF_PER_S
    assert abs(u_pf_pzem(pf) - sqrt(inst**2 + (r * 20.0 / sqrt(3))**2)) < 1e-12      # D-111 unchanged
    assert abs(u_pf_pzem(pf, row_age_s=0.75) - sqrt(inst**2 + (r * 0.75 / sqrt(3))**2)) < 1e-12
    assert PF_ROW_AGE_MEDIAN_S == 20.0 and USB_ROW_AGE_MEDIAN_S == 0.75


def test_usb_motor_uncertainty_is_not_larger_and_mega_is_unchanged():
    args = (2.0, 2.0, 3.0, 6.0, 0.30)
    mega = propagate_tpqi_uncertainty(*args)
    assert propagate_tpqi_uncertainty(*args, pzem_source="mega").u_tpqi == mega.u_tpqi
    usb = propagate_tpqi_uncertainty(*args, pzem_source="usb")
    assert usb.u_tpqi <= mega.u_tpqi and usb.tpqi == mega.tpqi       # score itself untouched
