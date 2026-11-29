from pathlib import Path

import pytest

from fixtures.stretch_metric import calculate_metric


def test_calculate_metric_kg1(capsys):
    fixtures_dir = Path(__file__).resolve().parent.parent / "fixtures"
    persona_path = fixtures_dir / "demo_case_kg1.json"
    
    metrics = calculate_metric(str(persona_path), "kg1")
    
    # kg1 = the official KG 1 (+ Anlage Kind) canonical schema: 51 fields. The demo twins case fills 24,
    # 6 are secure-page fields (tax IDs, IBAN), 1 signature, the rest optional/missing (child 3, partner details...).
    assert metrics["total"] == 51
    assert metrics["filled"]["count"] == 24
    assert metrics["secure_link"]["count"] == 6
    assert metrics["signature"]["count"] == 1
    assert metrics["missing"]["count"] == 20
    assert metrics["filled"]["pct"] == pytest.approx(100 * 24 / 51)


def test_calculate_metric_invalid_path():
    with pytest.raises(ValueError, match="persona_path must be within the fixtures directory"):
        calculate_metric("/tmp/some_file.json", "kg1")

def test_calculate_metric_invalid_extension():
    fixtures_dir = Path(__file__).resolve().parent.parent / "fixtures"
    invalid_file = fixtures_dir / "stretch_metric.py"
    with pytest.raises(ValueError, match="persona_path must be a .json file"):
        calculate_metric(str(invalid_file), "kg1")
