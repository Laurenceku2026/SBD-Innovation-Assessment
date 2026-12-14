"""Streamlit integration checks with synthetic evidence and mocked external APIs."""
import unittest
from streamlit.testing.v1 import AppTest


APP = '''
import json
from unittest.mock import patch
import streamlit as st
import assessment
from test_voc_evidence import document, classify
st.session_state.update(lang="en", sbd_shell=True, organization_id="sbd", username="test")

def search(*args, **kwargs):
    return dict(n=205, hits=[document(i) for i in range(1,206)],
                pain_terms=kwargs["pain_terms"], query_log=[], errors=[])

def llm(prompt, *args, **kwargs):
    if 'Translate EVERY pain' in prompt:
        return '{"pains":[]}'
    if 'Classify EVERY supplied search document' in prompt:
        return classify(prompt)
    if st.session_state.get("fail_report"):
        raise RuntimeError("simulated final-report failure")
    assert "US tradespeople" in prompt
    assert "E000205" in prompt
    return "## Quantification overview\\nSynthetic integration result; no live AI used."

with patch.object(assessment, "_ai_config", return_value=("synthetic", "https://example.invalid", "test")), \
     patch.object(assessment, "_call_llm", side_effect=llm), \
     patch.object(assessment, "expand_bilingual_terms", return_value=("电动工具", "power tools", [])), \
     patch.object(assessment, "search_all_markets", side_effect=search), \
     patch.object(assessment, "search_patents_and_competitors", return_value={"n":0,"hits":[],"errors":[]}), \
     patch.object(assessment, "render_enterprise_main_brand"), \
     patch.object(assessment, "render_enterprise_sidebar_brand"), \
     patch.object(assessment, "is_enterprise_user", return_value=True):
    assessment.render_innovation_app()
'''


class AppFlowTests(unittest.TestCase):
    def run_case(self, fail=False):
        app = AppTest.from_string(APP, default_timeout=60).run()
        app.session_state["fail_report"] = fail
        app.text_input(key="inn_product_name").set_value("Power tools")
        app.text_input(key="inn_target_users").set_value("US tradespeople")
        app.text_area(key="inn_user_pains").set_value("振动导致手麻疲劳\n噪音大影响听力")
        app.button(key="inn_submit").click().run(timeout=60)
        self.assertEqual(len(app.exception), 0)
        return app

    def test_full_search_review_report_and_excel_flow(self):
        app = self.run_case()
        self.assertEqual(app.session_state["innovation_evidence_review"]["reviewed_n"], 205)
        report = app.session_state["innovation_report"]
        self.assertIn("噪音大影响听力", report)
        self.assertIn("E000205", report)
        self.assertIn("Trigger reach", report)
        self.assertGreater(len(app.session_state["innovation_voc_excel"]), 1000)
        self.assertGreater(len(app.dataframe), 4)

    def test_final_ai_failure_preserves_visible_evidence_and_download(self):
        app = self.run_case(fail=True)
        self.assertTrue(any("simulated final-report failure" in e.value for e in app.error))
        self.assertEqual(app.session_state["innovation_evidence_review"]["reviewed_n"], 205)
        self.assertGreater(len(app.session_state["innovation_voc_excel"]), 1000)
        self.assertGreater(len(app.dataframe), 4)


if __name__ == "__main__":
    unittest.main()
