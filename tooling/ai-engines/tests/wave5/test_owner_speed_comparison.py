import numpy as np
from quant_factory.wave5.run_owner_speed_comparison import (
    extension_candidates,
    matched_controls,
    rank_and_tag,
)


def contracts():
    c = np.ones((40, 15))
    c[:, 0] = np.tile([10000, 25000, 50000, 100000, 200000], 8)
    c[:, 1:3] = [10.0, 5.0]
    c[:, 3] = 0
    return c


def test_extension_is_bounded_but_covers_each_new_speed_and_keeps_old_ids_out():
    c = contracts()
    rows = extension_candidates(c, 1000.0, True)
    assert all(max(r["plan"]) >= 20 for r in rows)
    assert {r["plan"][0] // 5 for r in rows if len(r["plan"]) == 1} == {4, 5, 6, 7}
    for r in rows:
        if len(r["plan"]) == 2:
            a, b = r["plan"]
            assert a // 5 == b // 5 or c[a, 0] == c[b, 0]


def test_matched_controls_cover_every_speed_at_all_packages_and_single_exam():
    rows = matched_controls(contracts(), 1000.0, True)
    assert {r["plan"][0] for r in rows if r["opening"] == 0} == set(range(40))
    for v in range(0, 40, 5):
        assert {r["opening"] for r in rows if r["plan"] == [v]} == {0, 1, 2}
    assert all(r["reinvest"] == 0.4 and not r["reserve"] for r in rows)


def test_research_only_winner_never_becomes_preferred_even_in_mixed_plan():
    variants = [{"schedule": "T3_BALANCED_EV"}, {"schedule": "T5_MAX_THROTTLE_YOLO"}]
    rows = [
        {"id": "base", "plan": [0], "median36": 10.0, "loss24": 20.0},
        {"id": "mixed", "plan": [0, 1], "median36": 1000.0, "loss24": 1.0},
    ]
    values = {r["id"]: np.zeros((10, 18)) for r in rows}
    values["mixed"][:, 1] = 1000.0
    values["base"][:, 1] = 10.0
    group = {"rows": rows}
    rank_and_tag(group, values, variants)
    assert group["rows"][0]["id"] == "mixed"
    assert group["rows"][0]["research_only"]
    assert group["preferred"] == "base"
