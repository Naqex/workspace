import json

import pytest
from quant_factory.wave5 import build_owner_budget_guide as guide
from quant_factory.wave5 import owner_budget_inputs as inputs


def test_incomplete_search_cannot_publish_a_winner(tmp_path, monkeypatch):
    monkeypatch.setattr(guide, "OUT", tmp_path)
    (tmp_path / "results.json").write_text(json.dumps({"complete": False}), encoding="utf-8")
    with pytest.raises(ValueError, match="Incomplete"):
        guide.build()


def test_changed_protocol_cannot_publish_a_winner(tmp_path, monkeypatch):
    monkeypatch.setattr(guide, "OUT", tmp_path)
    document = {
        "complete": True,
        "cross_cost_verified": True,
        "groups": [{}] * 36,
        "protocol": {"paths": [1, 1, 1]},
        "protocol_sha256": "0" * 64,
    }
    (tmp_path / "results.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="Protocol digest"):
        guide.build()


def test_future_data_manifest_rejected_before_opening_arrays(tmp_path, monkeypatch):
    monkeypatch.setattr(inputs, "OUT", tmp_path)
    (tmp_path / "inputs.json").write_text(json.dumps({"days": ["2099-01-01"]}), encoding="utf-8")
    with pytest.raises(ValueError, match="Development boundary"):
        inputs.load_inputs()
