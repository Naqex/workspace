import json

import pytest
from quant_core.io_utils import sha256_file
from quant_factory.wave5 import build_owner_personal_report as report


@pytest.fixture
def study(tmp_path, monkeypatch):
    out = tmp_path / "owner-interview"
    out.mkdir()
    (out / "protocol.json").write_text(json.dumps({"base_source_sha256": {}, "sources": {}}))
    (out / "confirmed").mkdir()
    raw = out / "confirmed" / "fixture.npz.zst"
    raw.write_bytes(b"synthetic publication binding fixture")
    data = {
        "complete": True,
        "protocol": json.loads((out / "protocol.json").read_bytes()),
        "protocol_sha256": sha256_file(out / "protocol.json"),
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
        "spend_vnd": 0,
        "screened": 1,
        "rows": [{"paths": 10000, "raw_file": raw.name, "raw_sha256": sha256_file(raw)}],
    }
    monkeypatch.setattr(report, "OUT", out)
    monkeypatch.setattr(report, "RUNTIME", tmp_path)
    return out, data


def publish(study):
    out, data = study
    (out / "results.json").write_text(json.dumps(data))
    return report.build()


def test_bound_zero_scope_study_publishes(study):
    assert publish(study).is_file()


@pytest.mark.parametrize("complete", [False, None, 1])
def test_incomplete_study_cannot_publish(study, complete):
    study[1]["complete"] = complete
    with pytest.raises(ValueError, match="Incomplete or unbound"):
        publish(study)


def test_embedded_protocol_cannot_bypass_matching_file_hash(study):
    study[1]["protocol"]["scope"] = "changed after study"
    with pytest.raises(ValueError, match="Incomplete or unbound"):
        publish(study)


@pytest.mark.parametrize("counter", ["holdout_rows_analysed", "order_send_count", "spend_vnd"])
@pytest.mark.parametrize("bad_value", [1, -1, None, False, 0.0, "0", "missing"])
def test_nonzero_or_unverified_scope_cannot_publish(study, counter, bad_value):
    if bad_value == "missing":
        del study[1][counter]
    else:
        study[1][counter] = bad_value
    with pytest.raises(ValueError, match="scope violation"):
        publish(study)
    assert not (report.RUNTIME / "visuals/wave5_personal_10k.html").exists()
