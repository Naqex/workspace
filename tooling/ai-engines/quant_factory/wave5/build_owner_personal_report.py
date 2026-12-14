"""Publish the bounded interview comparison from its confirmed cashflow paths."""

from __future__ import annotations

import json
import re
from pathlib import Path

from quant_core.io_utils import atomic_write_text, sha256_file

from quant_factory.wave5.owner_budget_inputs import RUNTIME

OUT = RUNTIME / "owner-interview"


def build():
    data = json.loads((OUT / "results.json").read_bytes())
    protocol_path = OUT / "protocol.json"
    if (
        data.get("complete") is not True
        or data.get("protocol_sha256") != sha256_file(protocol_path)
        or data.get("protocol") != json.loads(protocol_path.read_bytes())
    ):
        raise ValueError("Incomplete or unbound personal study")
    for counter in ("holdout_rows_analysed", "order_send_count", "spend_vnd"):
        if type(data.get(counter)) is not int or data[counter] != 0:
            raise ValueError(f"Personal study scope violation: {counter}")
    for name, digest in {**data["protocol"]["base_source_sha256"], **data["protocol"]["sources"]}.items():
        if sha256_file(Path(__file__).with_name(name)) != digest:
            raise ValueError("Personal source drift")
    for row in data["rows"]:
        if row["paths"] != 10000 or sha256_file(OUT / "confirmed" / row["raw_file"]) != row["raw_sha256"]:
            raise ValueError("Unconfirmed personal case")
    template = Path(__file__).with_name("owner_budget_guide.template.html").read_text(encoding="utf-8")
    css = re.search(r"<style>(.*?)</style>", template, re.S).group(1)
    page = Path(__file__).with_name("owner_personal_report.template.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    page = page.replace("__CSS__", css).replace("__SCREENED__", str(data["screened"])).replace("__DATA__", payload)
    target = RUNTIME / "visuals/wave5_personal_10k.html"
    atomic_write_text(target, page)
    return target


if __name__ == "__main__":
    print(build())
