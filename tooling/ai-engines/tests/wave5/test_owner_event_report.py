import json

import pytest
from quant_core.io_utils import sha256_file
from quant_factory.wave5 import build_owner_event_report as publisher


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    out = tmp_path / "repair"
    study = out / "study"
    study.mkdir(parents=True)
    (out / "verifier").mkdir()
    protocol = {"source_sha256": {}}
    (study / "protocol.json").write_text(json.dumps(protocol))
    data = {
        "complete": True,
        "protocol": protocol,
        "protocol_sha256": sha256_file(study / "protocol.json"),
        "rows": [],
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
        "spend_vnd": 0,
    }
    monkeypatch.setattr(publisher, "OUT", out)
    monkeypatch.setattr(publisher, "RUNTIME", tmp_path)
    return out, data


def publish(fixture, valid_review=True):
    out, data = fixture
    p = out / "study/results.json"
    p.write_text(json.dumps(data))
    review = {"passed": valid_review, "result_sha256": sha256_file(p)}
    (out / "verifier/final-cash-review.json").write_text(json.dumps(review))
    return publisher.build()


def test_current_cash_audit_required(fixture):
    assert publish(fixture).is_file()
    with pytest.raises(ValueError, match="audit"):
        publish(fixture, False)


@pytest.mark.parametrize("key", ["holdout_rows_analysed", "order_send_count", "spend_vnd"])
@pytest.mark.parametrize("value", [1, None, False, "0"])
def test_scope_poison_rejects_even_with_matching_review(fixture, key, value):
    fixture[1][key] = value
    with pytest.raises(ValueError, match="Scope violation"):
        publish(fixture)


def test_embedded_protocol_changed_after_run_rejected(fixture):
    fixture[1]["protocol"]["scope"] = "changed"
    with pytest.raises(ValueError, match="unbound"):
        publish(fixture)
