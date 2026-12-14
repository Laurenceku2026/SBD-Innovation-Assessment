"""Run the public US bilingual power-tool example without app credentials/AI."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if (ROOT / ".test-deps").exists():
    sys.path.insert(0, str(ROOT / ".test-deps"))

from voc_evidence import fallback_pain_terms, source_coverage
from voc_web_search import search_all_markets

pains = fallback_pain_terms(["振动", "噪音"])
pains[0].update(terms_zh="振动 手麻", terms_en="vibration")
pains[1].update(terms_zh="噪音 听力", terms_en="noise")

def progress(done, total):
    if done % 10 == 0 or done == total:
        print(f"Search {done}/{total}", flush=True)

payload = search_all_markets(["United States"], "电动工具", "power tools", pain_terms=pains, on_progress=progress)
output = ROOT / "validation"
output.mkdir(exist_ok=True)
(output / "us-power-tools-live-search.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
summary = dict(unique_documents=payload["n"], queries=len(payload["query_log"]), errors=len(payload["errors"]),
               sources=source_coverage(payload), scope="Live public search only; no AI classification or full-page scraping")
(output / "us-power-tools-live-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False), flush=True)
if not payload["n"] and payload["errors"]:
    raise RuntimeError("All live searches failed; see query log, check network access.")
