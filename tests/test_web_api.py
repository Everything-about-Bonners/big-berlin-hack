from pathlib import Path

ROOT = Path(__file__).parent.parent

def test_api_retry_logic():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    
    # Check if network error and retry logic are present
    assert "let isNetworkError = false;" in app_js
    assert "const isRetryable = isNetworkError || (res && [502, 503, 504].includes(res.status));" in app_js
    assert 'const canRetryMethod = ["GET", "POST"].includes(method.toUpperCase());' in app_js
    assert "if (isRetryable && canRetryMethod) {" in app_js
    assert "await new Promise(r => setTimeout(r, 1500));" in app_js
    
    # Check that network error mapping to friendly updating message exists
    assert 'throw new Error("The app is updating, please try again in a few seconds");' in app_js
    
    # Check that bare status code rule is respected
    assert "const cleanText = text.slice(0, 200).trim();" in app_js
    assert "const errorDetail = cleanText || `Request failed`;" in app_js
    assert "throw new Error(`Error ${res.status}: ${errorDetail}${errorIdText}`);" in app_js

