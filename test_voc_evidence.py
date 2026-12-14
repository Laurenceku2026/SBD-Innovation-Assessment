"""Regression checks for reported pain disappearance and US bilingual search."""
from io import BytesIO
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from voc_evidence import (
    US_SOURCES, build_query_plan, canonical_url, evidence_summary_markdown,
    expand_pain_terms, fallback_pain_terms, hypothesis_coverage, review_evidence,
    run_search, source_coverage,
)
from voc_web_search import MARKET_PROFILES, normalize_market_key, search_market_voc


def document(i, *, snippet="Vibration causes hand fatigue and the trigger is difficult to reach.", group="Communities"):
    return dict(evidence_id=f"E{i:06d}", title="Power tool user experience", snippet=snippet,
                source_group=group, platform="Reddit", market="United States", markets=["United States"],
                url=f"https://reddit.com/r/tools/comments/{i}", review_status="pending", hypothesis_ids=["P001"])


def classify(prompt):
    data = json.loads(prompt.split("\n", 1)[1])
    return json.dumps({"items": [dict(evidence_id=h["evidence_id"], relevant=True,
        pain_links=[dict(pain_id="P001", relation="supports", quote="Vibration causes hand fatigue")],
        discoveries=[dict(label="Trigger reach", quote="the trigger is difficult to reach")]) for h in data["documents"]]})


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.pains = fallback_pain_terms(["振动导致手麻疲劳", "噪音大影响听力"])

    def test_every_source_and_every_pain_are_actually_queried_bilingually_with_product(self):
        pains = fallback_pain_terms([f"振动问题{i}" for i in range(9)])
        plan = build_query_plan(["United States"], "电动工具", "power tools", pains, MARKET_PROFILES, normalize_market_key)
        self.assertTrue({name for name, _, _ in US_SOURCES} <= {q["requested_source"] for q in plan})
        for pain in pains:
            queries = [q for q in plan if q["pain_id"] == pain["pain_id"]]
            self.assertEqual({q["query_lang"] for q in queries}, {"en", "zh"})
            self.assertTrue(all(("power tools" if q["query_lang"] == "en" else "电动工具") in q["query"] for q in queries))

    def test_partial_translation_preserves_originals_ids_and_fallback(self):
        rows = expand_pain_terms(["振动", "noise"], lambda _: '{"pains":[{"pain_id":"P001","terms_zh":"振动","terms_en":"vibration"}]}')
        self.assertEqual([p["original"] for p in rows], ["振动", "noise"])
        self.assertEqual(rows[0]["translation_status"], "translated")
        self.assertIn("噪音", rows[1]["terms_zh"])
        self.assertEqual(rows[1]["translation_status"], "fallback")

    def test_global_canonical_dedup_keeps_market_and_query_provenance(self):
        def search(query, region, limit):
            return [dict(title="tool", snippet="noise", url="https://www.reddit.com/r/tools/?utm_source=test#comments")]
        payload = run_search(["United States", "Europe"], "电动工具", "power tools", self.pains, MARKET_PROFILES, normalize_market_key, search)
        self.assertEqual(payload["n"], 1)
        self.assertEqual(payload["hits"][0]["markets"], ["United States", "Europe"])
        self.assertGreater(len(payload["hits"][0]["query_ids"]), 20)
        self.assertEqual(canonical_url("https://example.com/?v=3&utm_medium=test#x"), "https://example.com/?v=3")

    def test_all_205_hits_reviewed_including_tail_and_new_pains(self):
        payload = dict(n=205, hits=[document(i) for i in range(1, 206)])
        review = review_evidence(payload, self.pains, "power tools", "US tradespeople", classify)
        self.assertEqual(review["reviewed_n"], 205)
        self.assertEqual(review["register"][0]["n"], 205)
        self.assertEqual(review["register"][0]["N"], 205)
        self.assertEqual(review["register"][1]["verdict"], "not found")
        self.assertEqual(review["discoveries"][-1]["evidence_id"], "E000205")
        summary = evidence_summary_markdown(payload, review, "zh")
        self.assertIn("噪音大影响听力", summary)
        self.assertIn("Trigger reach", summary)

    def test_invalid_quote_excluded_and_failure_visible(self):
        payload = dict(n=1, hits=[document(1)])
        def invalid(_):
            return json.dumps({"items":[dict(evidence_id="E000001", relevant=True,
                pain_links=[dict(pain_id="P001", relation="supports", quote="invented user quotation")], discoveries=[])]})
        review = review_evidence(payload, self.pains, "tool", "users", invalid)
        self.assertEqual(review["unreviewed_n"], 1)

        malformed_link = dict(items=[dict(evidence_id="E000001", relevant=True,
            pain_links=[dict(pain_id="P001", relation=["supports"], quote="vibration")], discoveries=[])])
        review = review_evidence(payload, self.pains, "tool", "users", lambda _:json.dumps(malformed_link))
        self.assertEqual(review["unreviewed_n"], 1)
        self.assertEqual(review["links"], [])
        self.assertEqual(review["register"][0]["verdict"], "incomplete")
        self.assertEqual(review["links"], [])
        self.assertEqual(payload["hits"][0]["review_status"], "failed")

    def test_malformed_batch_does_not_become_zero_evidence_success(self):
        payload = dict(n=2, hits=[document(1), document(2)])
        review = review_evidence(payload, self.pains, "tool", "users", lambda _: "bad JSON")
        self.assertEqual(review["unreviewed_n"], 2)
        self.assertEqual(len(review["review_errors"]), 2)
        self.assertTrue(all(r["verdict"] == "incomplete" for r in review["register"]))

    def test_safety_context_excluded_from_voc_denominator(self):
        payload = dict(n=2, hits=[document(1), document(2, group="Safety context")])
        review = review_evidence(payload, self.pains, "tool", "users", classify)
        self.assertEqual(review["reviewed_n"], 2)
        self.assertEqual(review["relevant_n"], 1)
        self.assertEqual(len(review["links"]), 1)
        self.assertIsNone(review["register"][0]["F"])

    def test_zero_hits_and_errors_are_in_source_coverage(self):
        def search(query, region, maximum):
            if "site:line.me" in query:
                raise TimeoutError("indexed content unavailable")
            return []
        payload = run_search(["United States"], "电动工具", "power tools", self.pains, MARKET_PROFILES, normalize_market_key, search)
        line = next(r for r in source_coverage(payload) if r["source"] == "LINE")
        self.assertEqual(line["query_errors"], 1)
        self.assertEqual(line["unique_documents"], 0)
        self.assertEqual(payload["n"], 0)
        review = review_evidence(payload, self.pains, "tool", "users", classify)
        self.assertEqual(review["register"][0]["verdict"], "incomplete")

    def test_ddgs_no_results_is_zero_but_network_error_is_not_hidden(self):
        from voc_web_search import _ddg_search
        class DDGSException(Exception):
            pass
        class FakeDDGS:
            exception = DDGSException("No results found.")
            def __init__(self, **kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def text(self, *args, **kwargs): raise self.exception
        with patch.dict("sys.modules", {"ddgs": SimpleNamespace(DDGS=FakeDDGS)}):
            self.assertEqual(_ddg_search("tool", "us-en", 5), [])
            FakeDDGS.exception = TimeoutError("network timeout")
            with self.assertRaises(TimeoutError):
                _ddg_search("tool", "us-en", 5)

    def test_invalid_json_field_types_remain_incomplete(self):
        payload = dict(n=1, hits=[document(1)])
        result = dict(items=[dict(evidence_id=["E000001"], relevant=True, pain_links=[], discoveries=[])])
        review = review_evidence(payload, self.pains, "tool", "users", lambda _:json.dumps(result))
        self.assertEqual(review["unreviewed_n"], 1)

    def test_empty_override_does_not_restore_unwanted_chinese_queries(self):
        with patch("voc_web_search._ddg_search", return_value=[]) as search:
            search_market_voc("United States", "电动工具", "power tools", hints_override={"zh": [], "en": ["{p} site:reddit.com"]})
        self.assertEqual(search.call_count, 1)

    def test_excel_contains_full_evidence_and_hypothesis_ledger(self):
        import pandas as pd
        from assessment import build_voc_excel_bytes, voc_block_for_prompt, REPORT_PROMPT_EN, REPORT_PROMPT_ZH
        payload = dict(n=205, hits=[document(i) for i in range(1,206)], pain_terms=self.pains, query_log=[])
        review = review_evidence(payload, self.pains, "tool", "users", classify)
        data = build_voc_excel_bytes(lang="en", pasted={"items":[]}, search_payload=payload,
            markets=["United States"], meta={"pain_threshold":1,"top_n":10}, evidence_review=review)
        workbook = pd.ExcelFile(BytesIO(data))
        self.assertEqual(len(pd.read_excel(workbook, "VOC_web_search")), 205)
        self.assertEqual(len(pd.read_excel(workbook, "Pain_review")), 2)
        self.assertEqual(len(pd.read_excel(workbook, "Pain_evidence_links")), 205)
        self.assertEqual(pd.read_excel(workbook, "Evidence_counts").iloc[0]["relevant_n"], 205)
        self.assertNotIn("n=0, N=0", voc_block_for_prompt({"n":0}, "en"))
        self.assertIn("{target_users}", REPORT_PROMPT_EN)
        self.assertIn("{target_users}", REPORT_PROMPT_ZH)


if __name__ == "__main__":
    unittest.main()
