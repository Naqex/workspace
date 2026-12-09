"""Publish verified corrected-model cash rankings without implying EA deployment."""

from __future__ import annotations

import json
import re
from pathlib import Path

from quant_core.io_utils import atomic_write_text, sha256_file

from quant_factory.wave5.owner_event_inputs import OUT, RUNTIME


def build():
    study = OUT / "study"
    data = json.loads((study / "results.json").read_bytes())
    if data.get("complete") is not True or data.get("protocol") != json.loads((study / "protocol.json").read_bytes()):
        raise ValueError("Incomplete/unbound event study")
    if data.get("protocol_sha256") != sha256_file(study / "protocol.json"):
        raise ValueError("Protocol digest mismatch")
    for key in ("holdout_rows_analysed", "order_send_count", "spend_vnd"):
        if type(data.get(key)) is not int or data[key] != 0:
            raise ValueError("Scope violation")
    for name, digest in data["protocol"]["source_sha256"].items():
        if sha256_file(Path(__file__).with_name(name)) != digest:
            raise ValueError("Corrected numerical source drift")
    for row in data["rows"]:
        if sha256_file(study / "confirmed" / row["raw_file"]) != row["raw_sha256"]:
            raise ValueError("Raw cash archive changed")
    reviewed = json.loads((OUT / "verifier/final-cash-review.json").read_bytes())
    if reviewed.get("passed") is not True or reviewed.get("result_sha256") != sha256_file(study / "results.json"):
        raise ValueError("Independent cash audit missing/stale")
    css_source = Path(__file__).with_name("owner_budget_guide.template.html").read_text(encoding="utf-8")
    css = re.search(r"<style>(.*?)</style>", css_source, re.S).group(1)
    page = Path(__file__).with_name("owner_event_report.template.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    page = page.replace("__CSS__", css).replace("__DATA__", payload)
    target = RUNTIME / "visuals/wave5_corrected_cash_rankings.html"
    atomic_write_text(target, page)
    return target


if __name__ == "__main__":
    print(build())
