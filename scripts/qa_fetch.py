#!/usr/bin/env python3
import json
import time
import urllib.request
import urllib.error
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
            "message": persona.get("message"),
            "move_in_date": persona.get("move_in_date")
        }
        
        # Omit None values
        payload = {k: v for k, v in payload.items() if v is not None}
        
        print(f"Fetching answer for persona '{persona.get('id', 'unknown')}'...")
        
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(LIVE_URL, data=data, headers={"Content-Type": "application/json"}, method="POST")
        
        while True:
            try:
                with urllib.request.urlopen(req, timeout=60.0) as response:
                    status_code = response.getcode()
                    resp_body = response.read()
                    
                    result_entry = {
                        "persona_id": persona.get("id"),
                        "request": payload,
                        "status_code": status_code,
                        "response": json.loads(resp_body)
                    }
                    results.append(result_entry)
                    print(f"Successfully fetched answer for '{persona.get('id', 'unknown')}'.")
                    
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
                    print(f"HTTP Error for persona '{persona.get('id', 'unknown')}': {e.code} - {err_body}")
                    results.append({
                        "persona_id": persona.get("id"),
                        "request": payload,
                        "status_code": e.code,
                        "error": err_body
                    })
                    break
            except Exception as e:
                print(f"Request Error for persona '{persona.get('id', 'unknown')}': {e}")
                results.append({
                    "persona_id": persona.get("id"),
                    "request": payload,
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
