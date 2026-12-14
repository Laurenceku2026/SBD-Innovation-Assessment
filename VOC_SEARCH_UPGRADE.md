# Bilingual VOC evidence audit

Every user-entered pain must remain visible and must be searched in Chinese and
English, including when the target market is the United States. The regression
example is power-tool vibration and noise (电动工具振动和噪音). Translation failure
is recorded as fallback; it must not be presented as successful translation.

## What changed

- Query 37 US sources across retailers, communities, video, editorial, complaints,
  public social pages and safety agencies. Each source is actually queried;
  zero results and search errors remain visible. Amazon, Reddit and YouTube also
  receive Chinese discovery queries and bilingual queries for every input pain.
- Remove the first-six-pains and first-180-documents limits. Deduplicate canonical
  URLs across markets, retain query provenance and assign stable evidence IDs.
- Review every retrieved title/snippet in batches. A validated exact excerpt and
  input pain ID are required for a support, partial-support or contradiction link.
  Invalid or missing model output remains incomplete.
- Always show the input pain register, additional discoveries, source coverage,
  evidence links and query logs. Preserve the Excel export if final report
  generation fails. The report starts with a program-generated audit table.
- Excel includes all raw search rows and the review ledger, so retrieved,
  reviewed, relevant and supporting document counts can be reconciled.

## Quantification and limits

`n` counts unique documents supporting or partially supporting a specific pain.
`N` counts relevant reviewed non-safety documents, including documents without a
pain. `r = n/N`; the existing frequency proxy is computed only when `N >= 8` and
`n > 0`: `F = clamp(round(10 * r / 0.30), 1, 10)`. These are purposively searched
document counts, not independent respondents or statistically representative
market prevalence. Querying a pain alone does not support it.

Desirability, Viability and Feasibility still require evidence for severity,
unmet need, willingness to pay, commercial economics and technical assumptions.
Missing evidence must remain unknown; search volume cannot fill those gaps.
Safety guidance is contextual and excluded from the VOC denominator.

Search uses publicly indexed titles/snippets. It does not read full review pages,
YouTube transcripts/comments or private LINE/social groups. US query targeting
does not verify an author's location. A source returning zero is visible and is
not evidence that a pain is absent. Exact excerpt validation checks grounding,
but model relevance judgments can still be wrong and are exposed for review.

Search concurrency is capped at four workers; review concurrency at three with
24 documents per batch. Broader coverage increases latency and AI calls. Final
reports receive the complete compact evidence ledger; very large runs can still
exceed a model context limit, while their Excel/evidence panel remains available.

## Validation

```powershell
python -m unittest test_voc_evidence test_app_flow -q
python -m compileall -q assessment.py voc_web_search.py voc_evidence.py
python scripts/live_search_smoke.py
```

The 14 regression/integration tests use mocked external services. They cover
205 documents (including the final document), nine input pains, bilingual
coverage, deduplication, malformed model output, excerpt validation, search
errors, the Excel ledger and final-report failure recovery.

A live public-search smoke run on December 14, 2026 returned 199 unique documents
from 62 queries with nine query errors across the 37-source plan. These are raw
search documents, not 199 validated pain reports. The live smoke run does not
validate the modified pipeline's AI classifications. Raw results, downloaded
production workbooks and local logs stay in ignored `validation/`.
