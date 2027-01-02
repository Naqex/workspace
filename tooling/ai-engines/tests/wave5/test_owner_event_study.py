import numpy as np
import pytest
from quant_factory.wave5.run_owner_event_study import candidates, selected, summarize


@pytest.mark.local_cache
def test_census_mirrors_profiles_and_owner_cash_ceiling():
    rows = candidates()
    assert len(rows) == 306 and len({r["id"] for r in rows}) == 306
    assert all(r["budget_m_vnd"] <= 10 for r in rows)
    templates = {}
    for r in rows:
        key = tuple(
            r[k]
            for k in (
                "budget_m_vnd",
                "exam_cap",
                "timing",
                "reinvest",
                "recoup",
                "next_package",
                "initial_tickets",
                "initial_sale_tickets",
            )
        )
        templates.setdefault(key, set()).add(r["profile"])
    assert all(len(group) == 3 for group in templates.values())


def test_stress_candidate_cannot_disappear_in_pooled_base_ranking():
    rows = []
    for profile in ("T2_SAFE_C00", "T3_BALANCED_EV", "C10_NEWS_ON"):
        for key, friction, net in [("base", 1.0, 100.0), ("stress", 1.5, 10.0)]:
            rows.append(
                {
                    "profile": profile,
                    "id": profile + key,
                    "friction": friction,
                    "24": {"monthly_ge5m_pct": net, "median_net_usd": net, "loss_pct": 1 / net},
                    "first_payout_capped_months": 1 / net,
                }
            )
    assert len(selected(rows)) == 6


def test_summary_excludes_refunds_and_rejects_nonfinite():
    v = np.zeros((2, 18))
    m = np.zeros((2, 36, 4))
    e = np.zeros((2, 4))
    m[:, :, 3] = 70
    summary = summarize(v, m, e, 25765.94)
    assert summary["24"]["median_trailing6_monthly_usd"] == 0
    m[0, 0, 1] = float("nan")
    with pytest.raises(ValueError):
        summarize(v, m, e, 25765.94)
