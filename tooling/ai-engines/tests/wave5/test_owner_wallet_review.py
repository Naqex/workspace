import numpy as np
import pytest
from quant_factory.wave5.owner_wallet_review import PARENT, SIGNALS, native_risk_view, risk_mapping


def mapping():
    return risk_mapping(PARENT.read_text(encoding="utf8"), SIGNALS.read_text(encoding="utf8"))


def test_native_risk_view_corrects_only_weights_and_preserves_parent():
    source = np.zeros((2, 20))
    source[:, 2] = [0.001606, 0.005894]
    before = source.copy()
    result, delta = native_risk_view(source, mapping())
    np.testing.assert_array_equal(source, before)
    np.testing.assert_array_equal(result[:, 2], [0.0016, 0.0059])
    np.testing.assert_array_equal(result[:, np.arange(20) != 2], before[:, np.arange(20) != 2])
    assert len(delta) == 2 and all(row["rows"] == 1 for row in delta)


@pytest.mark.parametrize("kind", ["nan", "unknown_risk", "wrong_asset", "shape"])
def test_unknown_or_poisoned_packed_identity_is_rejected(kind):
    source = np.zeros((1, 20))
    source[0, 2] = 0.001606
    if kind == "nan":
        source[0, 2] = np.nan
    elif kind == "unknown_risk":
        source[0, 2] = 0.0017
    elif kind == "wrong_asset":
        source[0, 0] = 1
    else:
        source = source[:, :19]
    with pytest.raises(ValueError):
        native_risk_view(source, mapping())


def test_ambiguous_engine_identity_cannot_select_a_favourable_risk():
    source = np.zeros((1, 20))
    source[0, 0] = 2
    source[0, 2] = 0.005
    weights = mapping()
    weights[4] = {**weights[4], "native_fraction": 0.006}
    with pytest.raises(ValueError, match="distinguish"):
        native_risk_view(source, weights)


def test_native_constant_mutation_is_detected_against_expected_weights():
    text = SIGNALS.read_text(encoding="utf8")
    modified = text.replace("m_baseRisk[0] = 0.16;", "m_baseRisk[0] = 0.26;", 1)
    weights = risk_mapping(PARENT.read_text(encoding="utf8"), modified)
    assert weights[0]["native_fraction"] != 0.0016
    source = np.zeros((1, 20))
    source[0, 2] = 0.001606
    result, _ = native_risk_view(source, weights)
    with pytest.raises(AssertionError):
        np.testing.assert_array_equal(result[:, 2], [0.0016])
