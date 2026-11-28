import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
AMTSHELFER_DOC = PROJECT_ROOT / "docs" / "amtshelfer.md"

def get_official_domains() -> list[str]:
    content = AMTSHELFER_DOC.read_text(encoding="utf-8")
    match = re.search(r"## Domain allowlist for the agent\s*```(?:text)?\n(.*?)```", content, re.DOTALL)
    if not match:
        raise ValueError("Could not find domain allowlist in docs/amtshelfer.md")
    
    domains_text = match.group(1)
    domains = [d.strip() for d in domains_text.replace('\n', ',').split(',') if d.strip()]
    
    all_domains = set(domains)
    for d in domains:
        try:
            idna_d = d.encode("idna").decode("ascii")
            if idna_d != d:
                all_domains.add(idna_d)
        except Exception:
            pass
            
    return sorted(list(all_domains))

OFFICIAL_DOMAINS = get_official_domains()
