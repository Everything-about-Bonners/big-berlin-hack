from pathlib import Path

import pytest

from fixtures.stretch_metric import calculate_metric


def test_calculate_metric_kg1(capsys):
    fixtures_dir = Path(__file__).resolve().parent.parent / "fixtures"
    persona_path = fixtures_dir / "demo_case_kg1.json"
    
    metrics = calculate_metric(str(persona_path), "kg1")
    
    # demo_case_kg1 has fields: family_name, tax_id
    # form_id = kg1 has fields:
    # - family_name (text, required, not sensitive, not signature) -> filled
    # - tax_id (text, required, sensitive, not signature) -> secure_link
    # - signature (text, required, not sensitive, signature) -> signature
    # Total fields = 3
    
    assert metrics["total"] == 3
    assert metrics["filled"]["count"] == 1
    assert metrics["filled"]["pct"] == pytest.approx(33.33333333333333)
    
    assert metrics["secure_link"]["count"] == 1
    assert metrics["secure_link"]["pct"] == pytest.approx(33.33333333333333)
    
    assert metrics["signature"]["count"] == 1
    assert metrics["signature"]["pct"] == pytest.approx(33.33333333333333)
    
    assert metrics["missing"]["count"] == 0
    assert metrics["missing"]["pct"] == 0.0

def test_calculate_metric_invalid_path():
    with pytest.raises(ValueError, match="persona_path must be within the fixtures directory"):
        calculate_metric("/tmp/some_file.json", "kg1")

def test_calculate_metric_invalid_extension():
    fixtures_dir = Path(__file__).resolve().parent.parent / "fixtures"
    invalid_file = fixtures_dir / "stretch_metric.py"
    with pytest.raises(ValueError, match="persona_path must be a .json file"):
        calculate_metric(str(invalid_file), "kg1")
