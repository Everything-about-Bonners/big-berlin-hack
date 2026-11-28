import json
import sys
from collections import Counter
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.forms.preview import build_fields
from app.forms import load_schema

def calculate_metric(persona_path: str, form_id: str = "berlin-anmeldung"):
    target_path = Path(persona_path).resolve()
    fixtures_dir = Path(__file__).resolve().parent
    
    if not target_path.is_relative_to(fixtures_dir):
        raise ValueError("Invalid path: persona_path must be within the fixtures directory.")
    if target_path.suffix != ".json":
        raise ValueError("Invalid file type: persona_path must be a .json file.")
    
    persona = json.loads(target_path.read_text(encoding="utf-8"))
    
    entered_fields = persona.get("fields", {})
    
    # We pass an empty set for secure_set to see all secure links requested
    preview_fields = build_fields(form_id, entered_fields, set())
    
    total = len(preview_fields)
    counts = Counter(p.status for p in preview_fields)
    
    print(f"Metrics for persona: {persona_path} (Form: {form_id})")
    print("-" * 50)
    print(f"Total form fields : {total}")
    
    results = {"total": total}
    for status in ["filled", "secure_link", "signature", "missing"]:
        count = counts[status]
        pct = (count / total) * 100 if total > 0 else 0
        results[status] = {"count": count, "pct": pct}
        
        # Map statuses to descriptions
        desc = {
            "filled": "Filled automatically",
            "secure_link": "Needing a secure link",
            "signature": "Needing signature",
            "missing": "Missing / Unfilled"
        }.get(status, status)
        
        print(f"{desc:25}: {count:2d} ({pct:5.1f}%)")
        
    return results

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python fixtures/calculate_stretch_metric.py <path_to_persona_json> [form_id]")
        sys.exit(1)
    
    calculate_metric(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "berlin-anmeldung")
