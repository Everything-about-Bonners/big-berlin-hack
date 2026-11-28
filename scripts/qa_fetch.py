#!/usr/bin/env python3
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

LIVE_URL = "https://35-234-86-120.sslip.io/api/ask"
PERSONAS_FILE = Path("tests/qa/personas.json")
OUTPUT_FILE = Path("tests/qa/raw_answers.json")

def main():
    if not PERSONAS_FILE.exists():
        print(f"Error: {PERSONAS_FILE} not found. Please create it or run from the project root.")
        return

    with open(PERSONAS_FILE, "r", encoding="utf-8") as f:
        personas = json.load(f)

    results = []

    for persona in personas:
        payload = {
            "message": persona.get("question") or persona.get("message"),
            "move_in_date": persona.get("move_in_date")
        }
        
        # Omit None values
        payload = {k: v for k, v in payload.items() if v is not None}
        
        city_slug = str(persona.get("city", "unknown")).lower().replace(" ", "_")
        service_slug = str(persona.get("service", "unknown")).lower().replace(" ", "_")
        persona_id = persona.get("id") or f"{city_slug}_{service_slug}"
        print(f"Fetching answer for persona '{persona_id}'...")
        
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(LIVE_URL, data=data, headers={"Content-Type": "application/json"}, method="POST")
        
        while True:
            try:
                with urllib.request.urlopen(req, timeout=60.0) as response:
                    status_code = response.getcode()
                    resp_body = response.read()
                    resp_json = json.loads(resp_body)
                    
                    result_entry = {
                        "id": persona_id,
                        "question": persona.get("question") or persona.get("message"),
                        "city": persona.get("city"),
                        "service": persona.get("service"),
                        "status_code": status_code,
                        "answer": resp_json.get("answer"),
                        "checklist": resp_json.get("checklist"),
                        "situation": resp_json.get("situation")
                    }
                    results.append(result_entry)
                    print(f"Successfully fetched answer for '{persona_id}'.")
                    
                    # Be nice to the rate limit (10/min) and wait a bit
                    time.sleep(2)
                    break
                    
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    retry_after = int(e.headers.get("Retry-After", 10))
                    print(f"Rate limited. Waiting for {retry_after} seconds...")
                    time.sleep(retry_after)
                    continue
                else:
                    err_body = e.read().decode("utf-8")
                    print(f"HTTP Error for persona '{persona_id}': {e.code} - {err_body}")
                    results.append({
                        "id": persona_id,
                        "question": persona.get("question") or persona.get("message"),
                        "status_code": e.code,
                        "error": err_body
                    })
                    break
            except Exception as e:
                print(f"Request Error for persona '{persona_id}': {e}")
                results.append({
                    "id": persona_id,
                    "question": persona.get("question") or persona.get("message"),
                    "error": str(e)
                })
                break

    # Ensure output directory exists
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
        
    print(f"\nFinished processing. Raw answers saved to {OUTPUT_FILE}")

if __name__ == "__main__":
    main()
