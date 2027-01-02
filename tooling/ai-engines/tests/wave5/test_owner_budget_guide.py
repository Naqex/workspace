import hashlib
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


def test_research_only_preferred_cannot_publish(tmp_path):
    protocol = {"schedules": ["T5_MAX_THROTTLE_YOLO"]}
    encoded = json.dumps(protocol, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    row = {"id": "t5", "plan": [0], "paths": 10000, "max_cash_error": 0.0, "research_only": True}
    document = {
        "schema": "owner-budget-results-v2-eight-speeds",
        "complete": True,
        "cross_cost_verified": True,
        "protocol": protocol,
        "protocol_sha256": hashlib.sha256(encoded.encode()).hexdigest(),
        "groups": [{"rows": [row], "preferred": "t5"} for _ in range(36)],
        "variants": [{"schedule": "T5_MAX_THROTTLE_YOLO"}],
        "source_sha256": {},
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
    }
    (tmp_path / "results.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="Research-only comparison gate"):
        guide.build(source=tmp_path)


def indexed_fixture(tmp_path, monkeypatch):
    monkeypatch.setattr(guide, "RUNTIME", tmp_path)
    (tmp_path / "confirmed").mkdir()
    archive = tmp_path / "confirmed/raw.npz.zst"
    archive.write_bytes(b"frozen raw member fixture")
    row = {
        "id": "5:o0:i0.4:r0",
        "plan": [0],
        "opening": 0,
        "reinvest": 0.4,
        "reserve": False,
        "research_only": False,
    }
    result = {
        "variants": [{"schedule": "T3_BALANCED_EV", "capital_usd": 10000}],
        "groups": [
            {
                "budget": 10,
                "sale": True,
                "friction": 1.0,
                "rows": [row],
                "path_file": archive.name,
                "path_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            }
        ],
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
    }
    (tmp_path / "results.json").write_text(json.dumps(result), encoding="utf-8")
    return result, archive


def test_data_index_resolves_exact_source_row_without_copying_profit(tmp_path, monkeypatch):
    result, _ = indexed_fixture(tmp_path, monkeypatch)
    guide.write_index(result, out=tmp_path)
    index = json.loads((tmp_path / "index.json").read_bytes())
    entry = index["cases"]["10:true:1:5:o0:i0.4:r0"]
    source = json.loads((tmp_path / "results.json").read_bytes())
    for part in entry["json_pointer"].split("/")[1:]:
        source = source[int(part)] if isinstance(source, list) else source[part]
    assert source["id"] == entry["row_id"] == entry["raw_member"]
    assert entry["profiles"] == ["T3_BALANCED_EV"]
    assert "median36" not in entry
    assert index["results_sha256"] == hashlib.sha256((tmp_path / "results.json").read_bytes()).hexdigest()


def test_changed_raw_archive_cannot_be_indexed_as_verified(tmp_path, monkeypatch):
    result, archive = indexed_fixture(tmp_path, monkeypatch)
    archive.write_bytes(b"different version")
    with pytest.raises(ValueError, match="archive digest"):
        guide.write_index(result, out=tmp_path)


def test_duplicate_case_key_cannot_silently_replace_an_index_entry(tmp_path, monkeypatch):
    result, _ = indexed_fixture(tmp_path, monkeypatch)
    result["groups"][0]["rows"] *= 2
    with pytest.raises(ValueError, match="Duplicate indexed case"):
        guide.write_index(result, out=tmp_path)


def test_incomplete_ticket_histories_are_unknown_not_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(guide, "RUNTIME", tmp_path)
    folder = tmp_path / "owner-budget-sequences"
    folder.mkdir()
    (folder / "results.json").write_text('{"complete":false}', encoding="utf-8")
    assert guide.load_ticket_histories({}, out=tmp_path) is None


def test_history_from_different_wallet_result_cannot_publish(tmp_path, monkeypatch):
    monkeypatch.setattr(guide, "RUNTIME", tmp_path)
    (tmp_path / "results.json").write_text("{}", encoding="utf-8")
    folder = tmp_path / "owner-budget-sequences"
    folder.mkdir()
    document = {"complete": True, "protocol": {"source_results_sha256": "0" * 64}}
    (folder / "results.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="version mismatch"):
        guide.load_ticket_histories({}, out=tmp_path)


def test_unreconciled_ticket_partition_cannot_publish(tmp_path, monkeypatch):
    result, _ = indexed_fixture(tmp_path, monkeypatch)
    result["groups"][0]["rows"][0]["mean_tickets"] = 2.0
    folder = tmp_path / "owner-budget-sequences"
    (folder / "raw").mkdir(parents=True)
    (folder / "raw/trace.zst").write_bytes(b"history archive fixture")
    protocol = {
        "source_results_sha256": hashlib.sha256((tmp_path / "results.json").read_bytes()).hexdigest(),
        "observer_source_sha256": {},
    }
    encoded = json.dumps(protocol, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    group = {
        **result["groups"][0],
        "monetary_parity": "EXACT_ALL18",
        "history_file": "trace.zst",
        "history_sha256": hashlib.sha256((folder / "raw/trace.zst").read_bytes()).hexdigest(),
    }
    group["rows"] = [
        {
            "id": result["groups"][0]["rows"][0]["id"],
            "paths": 10000,
            "patterns": [{"count": 10000, "pct": 100.0}],
            "ticket_means": {"bought": 2.0, "passed": 1.0, "failed": 0.0, "pending": 0.0},
        }
    ]
    document = {
        "complete": True,
        "protocol": protocol,
        "protocol_sha256": hashlib.sha256(encoded.encode()).hexdigest(),
        "groups": [group],
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
    }
    (folder / "results.json").write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="status partition"):
        guide.load_ticket_histories(result, out=tmp_path)
