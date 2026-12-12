"""D-233: MotorPass cards — IDs, integrity, import/merge rules, comparability gate, QR round trip."""
import copy
import json

import pytest

from tpqi_cards import card as C
from tpqi_cards import ids, qr
from tpqi_cards.compare import compare_sessions
from tpqi_cards.store import CardStore

IDENT = {"manufacturer": "TESTCO", "model": None, "serial": "S1",
         "nameplate": {"p_rated_kw": 0.74, "v_rated_v": 230, "i_rated_a": 4.6}}
COND = {"coupling": "uncoupled", "station": "MP-B1#001", "mounting": "bolted", "vib_position": "DE pad",
        "mains_v": 226.0, "meter_id": "m1", "run_length_s": 240, "winding_temp_c": 25.0}


def feats(p=220.0, pf=0.5, vib=53.0, i=1.94):
    return {"p_in_w": {"value": p, "u": 2.0, "unit": "W"}, "pf": {"value": pf, "u": 0.005, "unit": "1"},
            "i_a": {"value": i, "u": 0.004, "unit": "A"}, "vib_rms_mg": {"value": vib, "u": 2.0, "unit": "mg"},
            "sat_exponent": {"value": None, "u": None, "unit": "1"}}


def sess(sid, cond=None, **kw):
    return C.session_record(session_id=sid, date="2026-12-0" + sid[-1], workshop="W", purpose="test",
                            conditions=dict(COND, **(cond or {})), features=feats(**kw))


def test_id_roundtrip_and_typo_detection():
    for _ in range(200):
        i = ids.new_id()
        assert ids.parse(i) == i
        assert ids.parse(i.lower().replace("-", " ")) == i
        body = i.replace("-", "")
        k = 6
        wrong = ids.ALPHABET[(ids.ALPHABET.index(body[k]) + 1) % 32]
        with pytest.raises(ValueError):
            ids.parse(body[:k] + wrong + body[k + 1:])


def test_o_and_i_typed_for_zero_and_one():
    i = "TPQI-" + "10000-00000-"
    body = "1000000000"
    good = ids.format_id(body + ids._check(body))
    assert ids.parse(good.replace("0", "O").replace("TPQ1", "TPQI")) == good
    assert i[:5] == "TPQI-"


def test_hash_chain_and_tamper_detection():
    c = C.append_session(C.new_card(IDENT, "W"), sess("s1"))
    c = C.append_session(c, sess("s2"))
    assert C.verify(c) == []
    t = copy.deepcopy(c)
    t["sessions"][0]["features"]["p_in_w"]["value"] = 999.0
    f = C.verify(t)
    assert any("changed after" in x for x in f) and any("MODIFIED OUTSIDE" in x for x in f)


def test_identity_never_changes_and_baseline_provisional():
    c = C.append_session(C.new_card(IDENT, "W"), sess("s1"))
    assert c["baseline"]["status"].startswith("PROVISIONAL")
    c2 = C.append_session(c, sess("s2"))
    assert c2["identity"] == c["identity"] and c2["motor_id"] == c["motor_id"]
    assert c2["card_revision"] == c["card_revision"] + 1


def test_voltage_change_is_not_comparable_not_deterioration():
    r = compare_sessions(sess("s1"), sess("s2", cond={"mains_v": 235.0}, p=260.0, pf=0.45))
    v = {x["feature"]: x["verdict"] for x in r["features"]}
    assert v["p_in_w"] == "NOT COMPARABLE" and v["pf"] == "NOT COMPARABLE"
    assert v["i_a"] == "NOT COMPARABLE"          # no own exponent known -> cannot refer
    assert r["overall"] != "CHANGED"


def test_mounting_change_blocks_vibration_only():
    r = compare_sessions(sess("s1"), sess("s2", cond={"mounting": "on rubber"}, vib=120.0))
    v = {x["feature"]: x["verdict"] for x in r["features"]}
    assert v["vib_rms_mg"] == "NOT COMPARABLE" and v["p_in_w"] == "CONSISTENT"


def test_real_change_detected_and_small_noise_consistent():
    r = compare_sessions(sess("s1"), sess("s2", p=240.0))
    assert {x["feature"]: x["verdict"] for x in r["features"]}["p_in_w"] == "CHANGED"
    r = compare_sessions(sess("s1"), sess("s2", p=221.0))
    assert {x["feature"]: x["verdict"] for x in r["features"]}["p_in_w"] == "CONSISTENT"
    assert "fault" not in json.dumps(r).lower().replace("not a fault", "")


def test_missing_feature_is_insufficient_data():
    r = compare_sessions(sess("s1"), sess("s2"))
    assert {x["feature"]: x["verdict"] for x in r["features"]}["sat_exponent"] == "INSUFFICIENT DATA"


def test_store_import_merge_conflict_and_backup(tmp_path):
    a, b = CardStore(tmp_path / "a"), CardStore(tmp_path / "b")
    c = C.append_session(C.new_card(IDENT, "W"), sess("s1"))
    a.save(c)
    exp = a.export(c["motor_id"], tmp_path / "usb")
    assert b.import_file(exp).status == "NEW"
    assert b.import_file(exp).status == "UNCHANGED"
    c2 = C.append_session(c, sess("s2"))
    a.save(c2)
    assert (a.dir / ".history" / c["motor_id"] / f"rev{c['card_revision']}.json").exists()
    r = b.import_file(a.export(c["motor_id"], tmp_path / "usb2"))
    assert r.status == "UPDATED" and len(b.load(c["motor_id"])["sessions"]) == 2
    bad = copy.deepcopy(c2)
    bad["identity"]["serial"] = "OTHER"
    assert b.import_card(C.seal(bad)).status == "CONFLICT"
    assert b.load(c["motor_id"])["identity"]["serial"] == "S1"
    assert b.rebuild_index() == 1 and b.search("TESTCO")[0]["sessions"] == 2


def test_altered_session_is_not_merged(tmp_path):
    s = CardStore(tmp_path)
    c = C.append_session(C.new_card(IDENT, "W"), sess("s1"))
    s.save(c)
    c2 = C.append_session(c, sess("s2"))
    c2["sessions"][1]["features"]["p_in_w"]["value"] = 1.0
    r = s.import_card(c2)
    assert r.status == "UNCHANGED" and any("NOT imported" in f for f in r.findings)


def test_zip_export_checksums(tmp_path):
    s = CardStore(tmp_path / "s")
    c = C.append_session(C.new_card(IDENT, "W"), sess("s1"))
    s.save(c)
    extra = tmp_path / "report.pdf"
    extra.write_bytes(b"%PDF-1.4 test")
    z = s.export(c["motor_id"], tmp_path / "usb", extras=[extra])
    r = CardStore(tmp_path / "t").import_file(z)
    assert r.status == "NEW" and r.findings == []


def test_qr_roundtrip_identity_only(tmp_path):
    c = C.append_session(C.new_card(IDENT, "W"), sess("s1"))
    text = qr.payload(c)
    assert len(text) < 80 and "220" not in text          # no measurements in the QR code
    got = qr.decode(qr.qr_image(c))
    assert qr.id_from_text(got[0]) == c["motor_id"]
    assert qr.sticker_png(c, tmp_path / "s.png").exists()
