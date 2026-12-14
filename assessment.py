"""Innovation Analysis — standalone Streamlit Cloud app (TechLife child app).

Deploy: GitHub Laurenceku2026/Innovation-Analysis-SaaS, main file app.py.
Secrets (JWT, Supabase, AI) belong on this Cloud app, not the portal.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from io import BytesIO
from typing import Any, Dict, List, Tuple

import requests
import streamlit as st

from voc_web_search import (
    extract_json_object,
    format_channel_guide,
    format_tech_block,
    search_all_markets,
    search_patents_and_competitors,
)
from voc_evidence import (
    evidence_summary_markdown,
    expand_pain_terms,
    hypothesis_coverage,
    review_evidence,
    review_prompt_block,
    source_coverage,
)
from portal_enterprise_ui import (
    ensure_enterprise_session_defaults,
    is_enterprise_user,
    load_enterprise_branding,
    render_enterprise_main_brand,
    render_enterprise_sidebar_brand,
)

ICON_COLOR = "#8EC8E8"
PORTAL_HOME_URL = "https://techlife-app.streamlit.app"

CHANNEL_ALIASES = {
    "amazon": "Amazon",
    "amz": "Amazon",
    "小红书": "Xiaohongshu",
    "xiaohongshu": "Xiaohongshu",
    "xhs": "Xiaohongshu",
    "red": "Xiaohongshu",
    "京东": "JD",
    "jd": "JD",
    "淘宝": "Taobao",
    "taobao": "Taobao",
    "天猫": "Tmall",
    "tmall": "Tmall",
    "reddit": "Reddit",
    "app store": "App Store",
    "appstore": "App Store",
    "google play": "Google Play",
    "访谈": "Interview",
    "interview": "Interview",
    "工单": "Support ticket",
    "售后": "Support ticket",
    "ticket": "Support ticket",
    "nps": "NPS/survey",
    "问卷": "NPS/survey",
    "survey": "NPS/survey",
    "youtube": "YouTube",
    "tiktok": "TikTok",
    "抖音": "Douyin",
    "微博": "Weibo",
    "facebook": "Facebook",
    "instagram": "Instagram",
}


def _secret(*keys: str, default: str = "") -> str:
    for key in keys:
        try:
            value = st.secrets.get(key)
        except Exception:
            value = None
        if value:
            return str(value).strip().strip('"').strip("'")
        value = os.getenv(key)
        if value:
            return str(value).strip().strip('"').strip("'")
    return default


def _normalize_ai_base_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url:
        return url
    lower = url.lower()
    if lower.endswith("/v1") or "/v1/" in lower:
        return url
    # OpenAI SDK calls {base}/chat/completions; gateways like wqsoftware expect /v1.
    if "wqsoftware.net" in lower or "openai" in lower:
        return url + "/v1"
    return url


def _supabase_config() -> Tuple[str, Dict[str, str]]:
    url = _secret("SUPABASE_STOCK_URL", "SUPABASE_URL").rstrip("/")
    key = _secret("SUPABASE_STOCK_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_KEY")
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    return url, headers


def _ai_config() -> Tuple[str, str, str]:
    api_key = _secret("AI_API_KEY", "DEEPSEEK_API_KEY")
    base_url = _normalize_ai_base_url(
        _secret("AI_BASE_URL", "DEEPSEEK_BASE_URL", default="https://api.deepseek.com")
    )
    model = _secret("AI_MODEL_NAME", "DEEPSEEK_MODEL", default="gpt-6.2-sol")
    return api_key, base_url, model


def get_remaining_trials(user_id: str) -> int:
    if is_enterprise_user():
        return -1
    url, headers = _supabase_config()
    if not url or not headers.get("apikey") or not user_id:
        return int(st.session_state.get("trials_left", 30) or 30)
    try:
        resp = requests.get(f"{url}/rest/v1/profiles?id=eq.{user_id}", headers=headers, timeout=20)
        if resp.status_code == 200 and resp.json():
            row = resp.json()[0]
            if row.get("organization_id") or row.get("subscription_tier") == "pro":
                return -1
            return int(row.get("free_trials_remaining", 30) or 0)
    except Exception:
        pass
    return int(st.session_state.get("trials_left", 30) or 30)


def consume_trial(user_id: str, app_name: str = "innovation") -> Tuple[bool, int, str]:
    if st.session_state.get("organization_id"):
        return True, -1, ""
    url, headers = _supabase_config()
    if not url or not headers.get("apikey"):
        return True, st.session_state.get("trials_left", 30), ""
    try:
        resp = requests.get(f"{url}/rest/v1/profiles?id=eq.{user_id}", headers=headers, timeout=20)
        if resp.status_code != 200 or not resp.json():
            return False, 0, "用户不存在"
        row = resp.json()[0]
        if row.get("organization_id"):
            return True, -1, ""
        current = row.get("free_trials_remaining", 30)
        tier = row.get("subscription_tier", "free")
        if tier == "pro":
            return True, -1, ""
        if current <= 0:
            return False, 0, "免费次数已用完，请升级后继续使用"
        patch = requests.patch(
            f"{url}/rest/v1/profiles?id=eq.{user_id}",
            headers=headers,
            json={"free_trials_remaining": current - 1},
            timeout=20,
        )
        if patch.status_code not in (200, 204):
            return False, 0, f"更新失败: {patch.text}"
        requests.post(
            f"{url}/rest/v1/usage_logs",
            headers=headers,
            json={
                "user_id": user_id,
                "app_name": app_name,
                "analysis_count": 1,
                "used_at": datetime.now().isoformat(),
            },
            timeout=20,
        )
        return True, current - 1, ""
    except Exception as exc:
        return False, 0, f"计数失败: {exc}"


def split_user_items(raw: str) -> List[str]:
    items: List[str] = []
    for line in (raw or "").splitlines():
        text = re.sub(r"^[\s·•\-\d\.、）)\]]+", "", line).strip()
        if text:
            items.append(text)
    return items


def format_numbered_items(items: List[str], empty_label: str) -> str:
    if not items:
        return empty_label
    return "\n".join(f"{i}. {item}" for i, item in enumerate(items, start=1))


def parse_voc_paste(raw: str) -> Dict[str, Any]:
    items: List[Dict[str, str]] = []
    by_channel: Dict[str, int] = {}
    for line in (raw or "").splitlines():
        text = line.strip()
        if not text:
            continue
        channel = "Unspecified"
        body = text
        tagged = re.match(r"^\[([^\]]+)\]\s*(.*)$", text)
        colon = re.match(r"^([^:：]{1,24})[:：]\s*(.+)$", text)
        token = ""
        if tagged:
            token, body = tagged.group(1).strip(), tagged.group(2).strip() or text
        elif colon:
            token, body = colon.group(1).strip(), colon.group(2).strip()
        if token:
            key = token.lower()
            channel = CHANNEL_ALIASES.get(key, token)
        by_channel[channel] = by_channel.get(channel, 0) + 1
        items.append({"channel": channel, "text": body})
    return {
        "n": len(items),
        "by_channel": by_channel,
        "items": items,
    }


def voc_block_for_prompt(parsed: Dict[str, Any], lang: str) -> str:
    if parsed["n"] <= 0:
        if lang == "zh":
            return (
                "【用户粘贴的 VOC 原文】未提供。仅此来源为空，不覆盖网页检索证据。"
                "使用网页摘要核对账本中的 n/N；没有支持证据的痛点保留为未验证假设。不得编造评论条数或 URL。"
            )
        return (
            "[User-pasted VOC] Not provided. Only this source is empty; this does not override web evidence. "
            "Use n/N from the reviewed web evidence ledger. Unsupported pains remain unverified. Do not invent review counts or URLs."
        )
    lines = [
        f"VOC_PASTED_COUNT={parsed['n']}",
        f"VOC_CHANNEL_COUNTS={json.dumps(parsed['by_channel'], ensure_ascii=False)}",
        "VOC_ITEMS_START",
    ]
    for i, item in enumerate(parsed["items"][:400], start=1):
        lines.append(f"{i}. [{item['channel']}] {item['text']}")
    lines.append("VOC_ITEMS_END")
    if lang == "zh":
        lines.append(
            "计数规则：n 只能来自以上条目；N 等于 VOC_PASTED_COUNT（或该渠道计数）。"
            "禁止把训练集记忆当成证据。未出现在列表中的痛点一律 L4。"
        )
    else:
        lines.append(
            "Counting rule: n may only come from the items above; N = VOC_PASTED_COUNT "
            "(or that channel's count). Never treat model memory as evidence. "
            "Pain points not in the list are L4."
        )
    return "\n".join(lines)


def markdown_to_docx(md_text: str, lang: str):
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, RGBColor

    def set_cell_border(cell):
        tc = cell._tc
        tc_pr = tc.get_or_add_tcPr()
        for edge in ("top", "left", "bottom", "right"):
            border = OxmlElement(f"w:{edge}")
            border.set(qn("w:val"), "single")
            border.set(qn("w:sz"), "4")
            border.set(qn("w:space"), "0")
            border.set(qn("w:color"), "CCCCCC")
            tc_pr.append(border)

    doc = Document()
    font_name = "Arial" if lang == "en" else "宋体"
    lines = md_text.split("\n")
    i = 0

    def parse_row(row: str) -> List[str]:
        cells = [cell.strip() for cell in row.split("|")]
        if cells and cells[0] == "":
            cells = cells[1:]
        if cells and cells[-1] == "":
            cells = cells[:-1]
        return cells

    while i < len(lines):
        line = lines[i]
        if line.startswith("# "):
            doc.add_heading(line[2:], level=1)
        elif line.startswith("## "):
            doc.add_heading(line[3:], level=2)
        elif line.startswith("### "):
            doc.add_heading(line[4:], level=3)
        elif line.startswith("|"):
            table_lines = []
            while i < len(lines) and lines[i].startswith("|"):
                table_lines.append(lines[i].strip())
                i += 1
            if len(table_lines) >= 2:
                headers = parse_row(table_lines[0])
                data_lines = table_lines[2:] if len(table_lines) > 1 and "---" in table_lines[1] else table_lines[1:]
                num_cols = len(headers)
                if num_cols > 0:
                    table = doc.add_table(rows=1 + len(data_lines), cols=num_cols)
                    table.style = "Table Grid"
                    table.autofit = True
                    table.width = Inches(6.5)
                    for row in table.rows:
                        for cell in row.cells:
                            set_cell_border(cell)
                    for col_idx, cell_text in enumerate(headers):
                        cell = table.cell(0, col_idx)
                        cell.text = cell_text
                        for paragraph in cell.paragraphs:
                            for run in paragraph.runs:
                                run.font.bold = True
                                run.font.name = font_name
                    for row_idx, data_line in enumerate(data_lines):
                        cells = parse_row(data_line)
                        for col_idx, cell_text in enumerate(cells):
                            if col_idx < num_cols:
                                cell = table.cell(row_idx + 1, col_idx)
                                cell.text = cell_text
                                for paragraph in cell.paragraphs:
                                    for run in paragraph.runs:
                                        run.font.name = font_name
                    doc.add_paragraph()
            continue
        elif line.strip():
            p = doc.add_paragraph(line)
            for run in p.runs:
                run.font.name = font_name
        else:
            doc.add_paragraph()
        i += 1
    return doc


REPORT_PROMPT_ZH = """
你是 DFSS / 创新顾问。界面语言中文：全文用中文。用户输入可中可英。检索已覆盖：各市场中英文 VOC、用户描述主张核对、专利、竞品。
本报告必须按 Innovation 三支柱组织：**Desirability（想不想要）/ Viability（值不值得）/ Feasibility（能不能做成）**。
Desirability=痛点与 VOC；Viability=创新的商业价值；Feasibility=技术+专利空白+竞品（格式借鉴产品可行性报告的竞品与技术可行性章节）。

硬性规则：
1. 禁止编造 URL、专利号、竞品型号、条数。只能引用 SEARCH_BLOCK / TECH_BLOCK 中的条目。VOC 证据必须来自网页检索，用户没有粘贴 VOC。
2. 用户填写的「痛点」和「技术创新」是假设/声称，不是结论。必须全部列出，并用检索结果判定：印证 / 部分印证 / 未印证 / 反证。未印证的假设不得抬高 D 或 T。
3. 痛点优先级见 <<<SCORE_RUBRIC>>>。F/S/U/W 都是 1–10 分，不是原始次数，因此 P 也在 1–10。仅对「印证/部分印证」或「检索新发现」的痛点计算可入选的 P。创新机会表：Top {top_n} + 所有 P≥{pain_threshold}。打分表必须列出 n、N、r=n/N、F、S、U、W、P。
4. Viability 分 V：有证据时 V=0.4×W + 0.3×可触达/渠道 + 0.3×单位经济；缺证据写未知。
5. Feasibility 分 T：T=0.4×技术就绪 + 0.3×IP空白 + 0.3×与竞品可差异化。用户声称的技术若专利/竞品已占，T 必须下调。
6. 创新指数 I=0.4×D + 0.3×V + 0.3×T（D/V/T 各 1–10）。三支柱都高才建议投入。
7. 尽量提供每市场3个有证据竞品；不足时明确缺口。缺失数据写未知，不补编。不要输出标题和基本信息表，从「量化总览」开始。
8. 目标用户：{target_users}。目标市场：{target_markets}。逐项检查目标用户相关性。网页条数不是独立用户人数。
9. SEARCH_BLOCK 是全部检索摘要分批核对后的账本。n/N/F 以程序账本为准，不自行重数或使用总检索数替换 N。必须保留每条输入痛点，即使未找到或核对未完成；单列新发现痛点和反证。证据不足时写未知，竞品不足3个时如实说明缺口，不得补编。

## 量化总览
先给创新指数 I 和三支柱表：支柱、1-10分、一句话、主要检索证据、最大缺口。并写清 I 的计算。
再给「假设核对表」：用户痛点假设、用户技术声称、检索判定、对 D/T 的影响。

---

# 支柱一　Desirability（用户想要吗 · 痛点）

## D1 用户痛点假设核对（必须覆盖全部用户填写项）
用户认为的痛点如下（假设，待检索证明）：
{user_pains}
列：用户原话、检索判定、n（账本中支持/部分支持该痛点的网页数）、N（相关已核对非安全背景网页={search_n}）、r=n/N、F(1-10)、S(1-10)、U(1-10)、W(1-10)、P、是否≥阈值 {pain_threshold}、证据等级、引用。未印证则 P 不可用于抬高 D。禁止把 n 直接当作 F。

## D1b 产品描述补充主张
产品简要描述：{product_description}
仅补充用户痛点框未覆盖的主张。

## D2 检索获得的 VOC（唯一证据来源）
每市场：信息渠道、检索结果、该市场痛点。美国市场覆盖所有实际检索来源，含 Reddit / YouTube / Amazon 等。相关已核对非安全背景网页 {search_n} 条；完整检索数与核对失败数见账本。必须区分：印证了用户假设的、以及用户没写但检索发现的新痛点。

## D3 信息获取渠道（尽量列全）
每市场一张表。必须覆盖 CHANNEL_GUIDE。
<<<CHANNEL_GUIDE>>>

## D4 JTBD 场景（按市场）

## D5 痛点清单与 P 分
先列用户假设及判定，再列检索新发现。来源列：用户假设-已印证 / 用户假设-未印证 / 检索发现。

## D6 创新机会表（Desirability 输出）
Top {top_n} + P≥{pain_threshold}。列：排名、机会、痛点、P、是否过阈值、创新方向、CTQ线索、市场。

---

# 支柱二　Viability（创新有没有价值）

评价的是「解决该痛点能换回多少可持续价值」，不是再列一遍痛点。

## V1 价值主张
每个高 P 痛点/机会：谁付钱、为何现在付钱、替代方案成本、可要溢价、购买频次、渠道能否变现。W 在此展开。

## V2 市场与渠道价值（按市场，借鉴可行性报告）
每市场简表：需求规模量级（标假设）、渠道结构、客户现有渠道（{channel_status} / {channel_detail}）、品牌（{brand_status}）、变现适合度。

## V3 Viability 评分表
列：机会ID、对应痛点、可触达用户、愿付溢价、年价值潜力（可粗算并标假设）、渠道匹配、V分、证据。对照销售目标 {sales_target} 与预算 {estimated_budget}。

## V4 价值风险
伪需求、只叫好不付钱、价格战、渠道进不去、回本过长。

---

# 支柱三　Feasibility（技术能不能做成 · 专利与竞品）

## F1 用户技术创新声称核对（必须覆盖全部）
用户认为的技术创新如下（声称，待专利/竞品检索证明）：
{user_tech_innovations}
列：用户原话、检索判定（空白/可规避/竞品已做/专利阻挡）、专利检索结果（仅 TECH_BLOCK URL）、技术就绪、IP空白、可差异化、T贡献、风险。
未检索到写「本次未找到公开专利，空白待专业 FTO」，禁止编公开号。

## F2 关键技术要求（借鉴可行性 4.1）
列：技术项、对应痛点、量化指标、客户能力（{tech_experience}）、预算匹配（{estimated_budget}）、风险。

## F3 竞品分析（借鉴可行性 2.1–2.3）
### F3.1 每市场至少 3 个竞品（品牌、型号、优劣、定价）
### F3.2 关键功能对比（功能 vs 竞品A/B/C vs 本方案 vs 空白）
### F3.3 技术/市场空白点（哪些痛点竞品没做、哪些专利已占）
竞品型号仅当 SEARCH/TECH 中出现或明确标「行业常识假设」。

## F4 开发周期与技术风险（可行性 4.2–4.3 格式）
阶段-时间-任务；风险-可能性-影响-对策。开发阶段输入：{dev_stage}。

## F5 Feasibility 评分
T 分及理由：技术就绪、IP 空白、与竞品差异、资源匹配。

---

# 综合建议（量化合成）
### C1 创新指数 I=0.4D+0.3V+0.3T，以及能否进入开发
### C2 哪些用户假设被证明、哪些被证伪
### C3 差异化定位 2–3 个选项
### C4 下一步 5 条：含 VOC 实地验证、专利 FTO、竞品拆机、渠道/定价实验

输入其他：{additional_info}

<<<VOC_BLOCK>>>
<<<SEARCH_BLOCK>>>
<<<TECH_BLOCK>>>

直接输出中文 Markdown。
"""

REPORT_PROMPT_EN = """
You are a DFSS / innovation advisor. UI language is English. Inputs may be Chinese or English.
Searches already cover: per-market Chinese+English VOC, verification of claims in the product description, patents, and competitors.
Organize the report around the three pillars of innovation: **Desirability / Viability / Feasibility**.
Desirability = pain points and VOC. Viability = commercial value of the innovation. Feasibility = technology + patent white space + competitors (borrow Product Feasibility report format for competitor and technical sections).

Hard rules:
1. Never invent URLs, patent numbers, competitor SKUs, or counts. Cite only SEARCH_BLOCK / TECH_BLOCK. VOC comes from web search only; the user did not paste VOC.
2. User-entered pains and technical innovations are HYPOTHESES/CLAIMS, not conclusions. List every one and verdict: supported / partial / not found / contradicted. Unsupported claims must not inflate D or T.
3. Pain priority: see <<<SCORE_RUBRIC>>>. F/S/U/W are 1–10 scores, not raw counts, so P is also 1–10. Only supported/partial or search-discovered pains may get a computable P. Table: Top {top_n} plus all P>={pain_threshold}. Scoring tables MUST show n, N, r=n/N, F, S, U, W, P.
4. Viability V = 0.4*WTP + 0.3*reach/channel + 0.3*unit economics when evidence exists.
5. Feasibility T = 0.4*tech readiness + 0.3*IP white space + 0.3*differentiability. If patents/competitors already own the claimed tech, lower T.
6. Innovation index I = 0.4*D + 0.3*V + 0.3*T (each pillar 1–10). Recommend development only if all three are strong.
7. Aim for 3 evidenced competitors per market; explicitly report any shortfall. Missing data stays unknown. Start from "Quantification overview". No title/basics table.
8. Target users: {target_users}. Target markets: {target_markets}. Check relevance to these users; documents are not independent customers.
9. SEARCH_BLOCK is a ledger from batch review of all retrieved snippets. Use its computed n/N/F exactly; do not recount or replace N with retrieved total. Keep EVERY input pain, including not-found/incomplete rows. Separately show new discoveries and contradictions. Mark unsupported S/U/W unknown. If fewer than 3 competitors are evidenced, report the gap rather than inventing entries.

## Quantification overview
Give I and a three-pillar table (score, one-liner, search evidence, biggest gap). Show I arithmetic.
Then a hypothesis-check table: user pain hypotheses, user tech claims, search verdict, effect on D/T.

# Pillar 1 Desirability (do users want it)
## D1 Check every user-stated pain HYPOTHESIS
User-believed pains (hypotheses to prove or disprove):
{user_pains}
Columns: user wording, verdict, n (unique documents supporting or partially supporting this pain), N (relevant reviewed non-safety documents this run={search_n}), r=n/N, F(1-10), S(1-10), U(1-10), W(1-10), P, ≥threshold {pain_threshold}?, evidence grade, citation. Never use raw n as F. Documents are not independent customers.
Unsupported rows must not raise D.
## D1b Extra claims from the short description only if not already in the pain box.
Product description: {product_description}
## D2 VOC obtained by search (the only evidence source). Cover the actual US retail/community/video/editorial/complaint/public-social sources. {search_n} relevant reviewed non-safety documents; total retrieved and failed reviews are separate ledger counts. Separate: supports user hypothesis vs newly discovered pains.
## D3 Information channels — cover CHANNEL_GUIDE
<<<CHANNEL_GUIDE>>>
## D4 JTBD by market
## D5 Pain register with P (user hypothesis + verdict first, then search-discovered; source column required)
## D6 Opportunity table: Top {top_n} + P>={pain_threshold}

# Pillar 2 Viability (is the innovation worth it)
This is value, not a repeat of pains.
## V1 Value proposition per high-P pain: who pays, why now, substitute cost, price premium, frequency, channel capture. Expand W here.
## V2 Market and channel value by market (borrow Feasibility 1.1 / 3.x). Use {channel_status}, {channel_detail}, {brand_status}.
## V3 Viability score table vs {sales_target} and {estimated_budget}
## V4 Value risks (false demand, no WTP, channel lock-out, long payback)

# Pillar 3 Feasibility (can we build it — patents and competitors)
## F1 Check every user-claimed technical innovation
User-believed innovations (claims to verify vs patents/competitors):
{user_tech_innovations}
Columns: user wording, verdict (white space / design-around / competitor already has it / blocking patent), TECH_BLOCK URLs only, readiness, IP white space, differentiability, T contribution, risk.
If none found: "no public patent this run; FTO still required".
## F2 Key technical requirements (Feasibility 4.1 style) vs {tech_experience} and {estimated_budget}
## F3 Competitor analysis (Feasibility 2.1–2.3)
F3.1 >=3 competitors per market; F3.2 feature comparison; F3.3 white space vs patents and competitor features.
## F4 Schedule and tech risks (4.2–4.3). Stage={dev_stage}
## F5 Feasibility score T

# Synthesis
C1 Innovation index I=0.4D+0.3V+0.3T and go / no-go
C2 Which user hypotheses were supported vs falsified
C3 2–3 positioning options
C4 Five next steps including field VOC, patent FTO, competitor teardown, pricing/channel test

Other: {additional_info}

<<<VOC_BLOCK>>>
<<<SEARCH_BLOCK>>>
<<<TECH_BLOCK>>>

Output English Markdown only.
"""


TEXTS = {
    "zh": {
        "title": "Innovation Assessment 创新评估",
        "back": "← 返回应用导航",
        "return_portal": "返回门户",
        "sidebar_analyst": "分析师信息",
        "sidebar_title": "分析说明",
        "sidebar_how": """本系统把你填写的痛点和技术创新当作**假设**，再用网页 VOC 检索去印证或证伪（美国市场优先 Reddit / YouTube / Amazon），而不是让你自己贴 VOC。

**怎么做分析**
1. 填写产品、市场，以及你认为的痛点与技术创新。
2. 系统按市场检索测评、评论、社媒、专利与竞品。
3. 判定每条假设：印证 / 部分印证 / 未印证 / 反证；并补上你没写到的真实痛点。
4. 用公式打分，合成创新指数 I。

**痛点从哪来**
- 唯一证据来源：目标市场的中英文 VOC 检索（YouTuber、测评、电商评论等）
- 先核对你列出的假设是否被真实用户提到
- 再收录检索新发现的高频痛点

**如何量化创新**
- **P = 0.3×F + 0.3×S + 0.2×U + 0.2×W**。这里的 0.3/0.2 是**权重**。F、S、U、W 都必须先变成 **1–10 分**，所以 P 最大为 10，不会出现「次数×0.3>10」。
- **F 频次分**：不是提及次数。N 为相关已核对非安全背景网页数，n 为其中支持/部分支持该痛点的网页数，**r = n/N**。网页数不是用户人数。N≥8 且 n≥1 时 **F = min(10, max(1, round(10×r/0.30)))**。N 太小或 n=0 → F 未知。
- **S 严重度分（1–10）**：看这 n 条里后果有多糟（安全/退货/不可用→高；轻微抱怨→低）。没有后果用语 → 未知。
- **U 未满足分（1–10）**：这 n 条里有多少在说现有产品/竞品没解决。u=未解决条数/n，**U = min(10, max(1, round(10×u)))**。看不出 → 未知。
- **W 付费意愿分（1–10）**：只看是否出现愿加价、会买、换品、嫌贵但仍要解决。完全没有价格/购买用语 → 未知。
- 任一维未知则 **P 不可计算**。机会表：Top N + 所有 **P ≥ 阈值**（默认 1.0）。未印证的假设不得抬分。
- Desirability D：已验证痛点的 P 与证据等级
- Viability **V = 0.4×W + 0.3×渠道可达 + 0.3×单位经济**
- Feasibility **T = 0.4×技术就绪 + 0.3×IP空白 + 0.3×相对竞品可差异化**
- 创新指数 **I = 0.4×D + 0.3×V + 0.3×T**。三支柱都高才建议投入。""",
        "analyst_name_label": "分析人姓名",
        "analyst_name_ph": "请输入分析师姓名",
        "analyst_title_label": "分析人头衔（可选）",
        "analyst_title_ph": "例如：产品经理、创新顾问",
        "api_status": "AI API 状态",
        "api_configured": "✅ 已配置",
        "api_not_configured": "❌ 未配置，请在 Secrets 中设置 AI_API_KEY 或 DEEPSEEK_API_KEY",
        "input_title": "📝 产品信息",
        "input_lang_hint": "中英文均可输入。界面语言只决定报告语言；检索会同时做中文检索和英文检索。",
        "basic_info": "基本信息",
        "product_name": "产品名称",
        "product_name_ph": "例如：宠物智能饮水机 / Smart pet fountain",
        "product_desc": "产品简要描述",
        "product_desc_ph": "产品是什么、给谁用、主功能。中英文均可。",
        "user_pains": "你认为的用户痛点（假设，一行一条）",
        "user_pains_ph": "清洗困难，内壁发霉\n夜间噪音大，影响睡眠\n漏水泡坏地板",
        "user_pains_caption": "这是你的假设，不是结论。系统会用网页 VOC 检索印证或证伪，并补充你没写到的痛点。",
        "user_tech": "你认为的技术创新（声称，一行一条）",
        "user_tech_ph": "可拆洗紫外杀菌模块\n流量传感误差<5%\n食品级水路无死角",
        "user_tech_caption": "这是你的技术声称。系统会检索专利与竞品，判断空白、可规避还是已被占。",
        "target_markets": "目标市场",
        "market_options": ["中国大陆", "美国", "欧洲", "东南亚", "日本", "其他"],
        "custom_market": "其他市场（逗号分隔）",
        "target_users": "目标用户群体",
        "target_users_ph": "例如：25-40岁城市中产、养猫人群",
        "market_channel": "市场与销售渠道",
        "channel_status": "现有销售渠道情况",
        "channel_options": ["有成熟渠道", "有部分渠道", "渠道较弱", "无渠道/从零开始"],
        "channel_detail": "销售渠道详情",
        "channel_detail_ph": "例如：天猫旗舰店、京东自营、部分线下宠物店",
        "brand_status": "品牌认知度",
        "brand_options": ["高（知名）", "中（行业内有认知）", "低（需从零建设）"],
        "tech_capability": "技术能力",
        "tech_experience_label": "相关技术经验",
        "tech_experience_ph": "例如：智能硬件/IoT、App、结构、供应链",
        "dev_stage": "开发阶段",
        "stage_options": ["概念/想法", "调研中", "已立项", "开发中", "已有样机"],
        "business_goals": "商业目标",
        "estimated_budget_label": "预估研发预算",
        "estimated_budget_ph": "例如：50-100万，或具体金额",
        "sales_target": "首年销售目标",
        "sales_target_ph": "例如：1000万人民币",
        "other_info": "其他信息",
        "other_ph": "已有调研、竞品、特殊约束等",
        "voc_title": "VOC 证据（可选粘贴，中英文均可）",
        "voc_caption": "一行一条，中英文都行。格式：[渠道] 原文。系统还会按市场检索网页 VOC；美国市场优先 Reddit、YouTube、Amazon 等消费者渠道。",
        "voc_ph": "[Amazon] 清洗太麻烦，内壁发霉，已退货\n[小红书] 噪音太大晚上不敢开\n[访谈] 每周清洁要半小时，拆不干净\n[工单] 漏水泡坏地板要求赔偿",
        "voc_preview": "已识别粘贴 {n} 条，渠道分布：{channels}",
        "web_search_label": "按目标市场网页检索 VOC（美国优先 Reddit / YouTube / Amazon）",
        "pain_threshold_label": "痛点纳入阈值 P（1–10）",
        "pain_threshold_help": "P=0.3×频次+0.3×严重度+0.2×未满足+0.2×付费意愿。第7部分先出 Top N；凡 P≥阈值的机会全部列入，所以可以多于 N 条。默认 1.0。",
        "top_n_label": "至少输出机会数（Top N）",
        "submit_btn": "🚀 开始创新分析",
        "product_name_missing": "请填写产品名称",
        "api_key_missing": "AI API Key 未配置",
        "generating": "正在分析证据与痛点量化…",
        "progress_preparing": "整理中英文检索词与 VOC 计数…",
        "progress_search": "按市场检索 VOC，并核对描述主张、专利与竞品…",
        "progress_analyzing": "按 Desirability / Viability / Feasibility 撰写中文报告…",
        "progress_finishing": "整理创新分析报告…",
        "error_prefix": "分析失败：",
        "report_title": "📄 创新分析报告",
        "download_section": "📥 下载",
        "download_btn": "下载 Word 文档",
        "download_excel": "下载 Excel（VOC 数据库）",
        "method_title": "如何量化创新",
        "clear_btn": "清除报告并重新填写",
        "footer": "创新分析模块 · 证据优先于推断",
    },
    "en": {
        "title": "Innovation Assessment",
        "back": "← Back to app navigation",
        "return_portal": "Back to portal",
        "sidebar_analyst": "Analyst",
        "sidebar_title": "How analysis works",
        "sidebar_how": """Your pain points and technical innovations are **hypotheses**. The system searches the web to prove or disprove them, with US consumer media prioritized (Reddit, YouTube, Amazon). You do not paste VOC.

**How it runs**
1. Enter the product, markets, and the pains/tech you believe matter.
2. The app searches reviews, social, patents, and competitors by market (US: Reddit / YouTube / Amazon first).
3. Each hypothesis is marked supported / partial / not found / contradicted; new real pains are added.
4. Scores are combined into innovation index I.

**Where pains come from**
- Only evidence source: web VOC search (US consumer/media channels prioritized)
- First check whether your listed hypotheses appear in real user language
- Then add high-frequency pains you did not list

**How innovation is quantified**
- **P = 0.3×F + 0.3×S + 0.2×U + 0.2×W**. The 0.3/0.2 are **weights**. F, S, U, W are first scaled to **1–10**, so P cannot exceed 10. Raw mention count is never multiplied.
- **F frequency score**: N = relevant reviewed non-safety documents, n = those supporting/partly supporting this pain, **r = n/N**. Documents are not customers. If N≥8 and n≥1, **F = min(10, max(1, round(10×r/0.30)))** (30% share = 10). Else F unknown.
- **S severity (1–10)**: how bad the consequence is in those n snippets (safety/returns/unusable high; mild gripe low). No consequence language → unknown.
- **U unmet (1–10)**: share of the n snippets saying current/competitor products fail. u = unsolved/n, **U = min(10, max(1, round(10×u)))**. Cannot tell → unknown.
- **W WTP (1–10)**: only if text shows pay-more / would-buy / switch / too-expensive-but-need-it. No price or purchase language → unknown.
- If any factor is unknown, **P is not computable**. Opportunity table: Top N + every **P ≥ threshold** (default 1.0). Unsupported hypotheses must not raise scores.
- Desirability D: P and evidence grade of *verified* pains
- Viability **V = 0.4×W + 0.3×reach/channel + 0.3×unit economics**
- Feasibility **T = 0.4×tech readiness + 0.3×IP white space + 0.3×differentiability vs competitors**
- Innovation index **I = 0.4×D + 0.3×V + 0.3×T**. Invest only if all three are strong.""",
        "analyst_name_label": "Analyst name",
        "analyst_name_ph": "Your name",
        "analyst_title_label": "Title (optional)",
        "analyst_title_ph": "e.g., Product Manager",
        "api_status": "AI API status",
        "api_configured": "✅ Configured",
        "api_not_configured": "❌ Missing AI_API_KEY or DEEPSEEK_API_KEY in Secrets",
        "input_title": "📝 Product information",
        "input_lang_hint": "Chinese or English input is fine. UI defaults to English. Search prioritizes US consumer media (Reddit, YouTube, Amazon) when the United States is selected.",
        "basic_info": "Basics",
        "product_name": "Product name",
        "product_name_ph": "e.g., Smart pet fountain / 宠物智能饮水机",
        "product_desc": "Short description",
        "product_desc_ph": "What it is, who it is for, main functions. Chinese or English.",
        "user_pains": "Pains you believe (hypotheses, one per line)",
        "user_pains_ph": "Hard to clean, mold inside\nToo noisy at night\nLeaks damage the floor",
        "user_pains_caption": "These are hypotheses, not conclusions. Web VOC search will support or falsify them and add pains you missed.",
        "user_tech": "Technical innovations you claim (one per line)",
        "user_tech_ph": "Detachable UV sterilization module\nFlow-sensor error <5%\nDead-corner-free food-grade water path",
        "user_tech_caption": "These are claims. Patent and competitor search will judge white space, design-around, or already taken.",
        "target_markets": "Target markets",
        "market_options": ["Mainland China", "United States", "Europe", "Southeast Asia", "Japan", "Others"],
        "custom_market": "Other markets (comma separated)",
        "target_users": "Target users",
        "target_users_ph": "e.g., urban cat owners aged 25–40",
        "market_channel": "Market & sales channels",
        "channel_status": "Current sales-channel status",
        "channel_options": ["Mature channels", "Partial channels", "Weak channels", "No channels / start from scratch"],
        "channel_detail": "Sales-channel details",
        "channel_detail_ph": "e.g., Tmall flagship, JD, some pet stores",
        "brand_status": "Brand awareness",
        "brand_options": ["High (well-known)", "Medium (industry-known)", "Low (need to build)"],
        "tech_capability": "Technical capability",
        "tech_experience_label": "Relevant tech experience",
        "tech_experience_ph": "e.g., IoT, App, mechanical, supply chain",
        "dev_stage": "Development stage",
        "stage_options": ["Idea/Concept", "Researching", "Project approved", "Developing", "Prototype ready"],
        "business_goals": "Business goals",
        "estimated_budget_label": "Estimated R&D budget",
        "estimated_budget_ph": "e.g., 0.5–1M, or a specific amount",
        "sales_target": "First-year sales target",
        "sales_target_ph": "e.g., 10M RMB / 2M USD",
        "other_info": "Other information",
        "other_ph": "Existing research, competitors, constraints",
        "voc_title": "VOC evidence (optional paste; Chinese or English)",
        "voc_caption": "One item per line, Chinese or English. Format: [channel] quote. The app also searches web VOC per market, with US consumer media prioritized (Reddit, YouTube, Amazon).",
        "voc_ph": "[Amazon] Too hard to clean, mold inside, returned\n[Xiaohongshu] Too noisy at night\n[Interview] Weekly cleaning takes 30 minutes\n[Ticket] Leak damaged the floor",
        "voc_preview": "Recognized {n} pasted items, by channel: {channels}",
        "web_search_label": "Run web VOC search per market (US priority: Reddit / YouTube / Amazon)",
        "pain_threshold_label": "Pain inclusion threshold P (1–10)",
        "pain_threshold_help": "P=0.3×frequency+0.3×severity+0.2×unmet+0.2×WTP. Part 7 always lists Top N, then adds every opportunity with P≥threshold (so it can exceed N). Default 1.0.",
        "top_n_label": "Minimum opportunities (Top N)",
        "submit_btn": "🚀 Start innovation analysis",
        "product_name_missing": "Please enter the product name",
        "api_key_missing": "AI API Key not configured",
        "generating": "Analyzing evidence and pain quantification…",
        "progress_preparing": "Preparing bilingual search terms and VOC counts…",
        "progress_search": "Searching VOC by market, plus patents and competitors for your claims…",
        "progress_analyzing": "Writing the English report across Desirability / Viability / Feasibility…",
        "progress_finishing": "Assembling the report…",
        "error_prefix": "Analysis failed: ",
        "report_title": "📄 Innovation Analysis Report",
        "download_section": "📥 Download",
        "download_btn": "Download Word",
        "download_excel": "Download Excel (VOC database)",
        "method_title": "How innovation is quantified",
        "clear_btn": "Clear report and edit inputs",
        "footer": "Innovation Analysis · evidence before inference",
    },
}


def _call_llm(prompt: str, api_key: str, base_url: str, model: str, *, max_tokens: int = 8000, temperature: float = 0.3) -> str:
    from openai import OpenAI

    client = OpenAI(api_key=api_key, base_url=base_url)
    kwargs = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    try:
        response = client.chat.completions.create(**kwargs)
    except Exception:
        # Some gateways (e.g. gpt-6.2-sol via wqsoftware) reject max_tokens or temperature.
        kwargs.pop("temperature", None)
        try:
            response = client.chat.completions.create(**kwargs)
        except Exception:
            kwargs.pop("max_tokens", None)
            response = client.chat.completions.create(**kwargs)
    return response.choices[0].message.content or ""


def _heuristic_bilingual_terms(
    product_name: str, product_description: str
) -> Tuple[str, str, List[Dict[str, str]]]:
    """Fallback when the LLM fails to return usable bilingual search terms."""
    blob = f"{product_name}\n{product_description or ''}".strip()
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", blob))
    has_en = bool(re.search(r"[A-Za-z]{3,}", blob))
    zh = product_name if has_cjk else product_name
    en = product_name if has_en or not has_cjk else product_name
    claims: List[Dict[str, str]] = []
    for line in split_user_items(product_description or ""):
        line_cjk = bool(re.search(r"[\u4e00-\u9fff]", line))
        line_en = bool(re.search(r"[A-Za-z]{3,}", line))
        claims.append(
            {
                "text": line,
                "kind": "feature",
                "terms_zh": line if line_cjk else "",
                "terms_en": line if line_en else line,
            }
        )
    return zh, en, claims


def expand_bilingual_terms(
    product_name: str, product_description: str, api_key: str, base_url: str, model: str
) -> Tuple[str, str, List[Dict[str, str]]]:
    prompt = (
        "User text may be Chinese, English, or mixed. Return JSON only (no markdown, no commentary):\n"
        "{\"product_zh\":\"...\",\"product_en\":\"...\","
        "\"claims\":[{\"text\":\"...\",\"kind\":\"tech_innovation|user_benefit|feature\","
        "\"terms_zh\":\"...\",\"terms_en\":\"...\"}]}\n"
        "product_en must be a natural English product/search phrase for US consumer media "
        "(Reddit, YouTube, Amazon reviews). product_zh is the Chinese search phrase.\n"
        "Extract EVERY concrete claim in the product description, especially technical innovations, "
        "mechanisms, materials, algorithms, structures. kind=tech_innovation for those. "
        "terms_zh/en are short search phrases for patents and reviews.\n\n"
        f"name: {product_name}\n"
        f"description: {product_description or ''}"
    )
    try:
        # gpt-6.2-sol can be wordier than DeepSeek; give headroom so JSON is not truncated.
        raw = _call_llm(prompt, api_key, base_url, model, max_tokens=2500, temperature=0.1)
        data = extract_json_object(raw)
        zh = str(data.get("product_zh") or "").strip()
        en = str(data.get("product_en") or "").strip()
        claims = []
        for item in data.get("claims") or []:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            claims.append(
                {
                    "text": text,
                    "kind": str(item.get("kind") or "feature").strip(),
                    "terms_zh": str(item.get("terms_zh") or text).strip(),
                    "terms_en": str(item.get("terms_en") or text).strip(),
                }
            )
        if zh or en or claims:
            return zh or product_name, en or product_name, claims
    except Exception:
        pass
    return _heuristic_bilingual_terms(product_name, product_description)


def score_rubric_markdown(lang: str, search_n: int) -> str:
    n_total = int(search_n or 0)
    if lang == "zh":
        return f"""**F/S/U/W 都是 1–10 分，不是原始次数。** 公式里的 0.3、0.2 是权重，因此 **P 落在 1–10**，不会出现「提及次数×0.3>10」。

本次已核对且相关的非安全背景网页 **N = {n_total}**。n/N/F 使用 SEARCH_BLOCK 程序账本；网页数不是独立用户或评论人数。**r = n/N**。

| 符号 | 数据怎么来 | 如何变成 1–10 分 |
|------|------------|------------------|
| **F 频次分** | 提及率 r=n/N，不是 n 本身 | N≥8 且 n≥1：**F = min(10, max(1, round(10×r/0.30)))**。r≥0.30 → F=10。否则 F=未知 |
| **S 严重度分** | 这 n 条 VOC 的后果用语 | 10 安全/伤人/财产损坏；8 退货/不能用；6 经常费时；4 轻度抱怨；2 口味偏好。无后果用语 → 未知 |
| **U 未满足分** | 这 n 条里说现有产品/竞品没解决的比例 u | **U = min(10, max(1, round(10×u)))**。看不出 → 未知 |
| **W 付费意愿分** | 这 n 条里的加价/会买/换品/嫌贵仍要解决 | 10 明确愿加价或已为替代方案付钱；7 解决了就会买；4 仅暗示有价值。全无价格/购买用语 → 未知 |

**P = 0.3×F + 0.3×S + 0.2×U + 0.2×W**。任一维为未知则 P=不可计算。报告表格必须同时给出 n、N、r、F、S、U、W、P。"""
    return f"""**F, S, U, W are 1–10 scores, not raw counts.** The 0.3 and 0.2 in P are weights, so **P stays in 1–10**. Never do 0.3 × mention-count.

Relevant reviewed non-safety documents this run **N = {n_total}**. Use n/N/F from the computed SEARCH_BLOCK ledger. Documents are not independent customers/reviews. **r = n/N**.

| Symbol | Data | Scale to 1–10 |
|------|------|------|
| **F frequency** | share r=n/N, not n | If N≥8 and n≥1: **F = min(10, max(1, round(10×r/0.30)))**. r≥0.30 → F=10. Else unknown |
| **S severity** | consequence language in those n hits | 10 safety/injury/property; 8 return/unusable; 6 recurring time-cost; 4 mild gripe; 2 preference. No consequence words → unknown |
| **U unmet** | share u of the n hits saying current/competitor products fail | **U = min(10, max(1, round(10×u)))**. Cannot tell → unknown |
| **W WTP** | pay-more / would-buy / switch language in those n hits | 10 explicit extra pay or already paying a workaround; 7 would buy if solved; 4 value implied only. No price/purchase language → unknown |

**P = 0.3×F + 0.3×S + 0.2×U + 0.2×W**. If any factor is unknown, P is not computable. Tables must show n, N, r, F, S, U, W, P."""


def scoring_method_markdown(lang: str, threshold: float, top_n: int, search_n: int = 0) -> str:
    rubric = score_rubric_markdown(lang, search_n)
    if lang == "zh":
        return f"""用户填写的痛点与技术创新是**假设**。分数只来自网页检索到的 VOC / 专利 / 竞品，未印证的假设不得抬高分数。

{rubric}

机会表：先 **Top {top_n}**，再列入所有 **P ≥ {threshold:g}**。

**三支柱与创新指数**

| 支柱 | 评价什么 | 公式 |
|------|----------|------|
| D 想要吗 | 已验证痛点有多真、有多痛 | 已印证痛点的 P 与证据等级 |
| V 值得吗 | 能否变成可持续的钱 | **V = 0.4×W + 0.3×渠道可达 + 0.3×单位经济** |
| T 做得到吗 | 技术、专利空白、竞品是否已占 | **T = 0.4×技术就绪 + 0.3×IP空白 + 0.3×可差异化** |

**创新指数 I = 0.4×D + 0.3×V + 0.3×T**

三支柱都高才建议投入。D 高 V 低 = 不付钱；D 高 T 低 = 专利墙或做不出来。
"""
    return f"""User-entered pains and technical innovations are **hypotheses**. Scores use web VOC / patents / competitors only. Unsupported claims must not inflate scores.

{rubric}

Opportunity table: **Top {top_n}**, then every **P ≥ {threshold:g}**.

**Three pillars and innovation index**

| Pillar | Question | Formula |
|------|------|------|
| D desirability | Are verified pains real and acute? | P and evidence grade of supported pains |
| V viability | Can it become money? | **V = 0.4×W + 0.3×reach/channel + 0.3×unit economics** |
| T feasibility | Can we build it? Patents and competitors | **T = 0.4×readiness + 0.3×IP white space + 0.3×differentiability** |

**Innovation index I = 0.4×D + 0.3×V + 0.3×T**

Invest only if all three are strong. High D + low V = nobody pays. High D + low T = patent wall or cannot build.
"""


def report_header_markdown(
    *,
    lang: str,
    product_name: str,
    product_description: str,
    target_markets: str,
    target_users: str,
    tech_experience: str,
    estimated_budget: str,
    report_url: str,
    current_date: str,
    analyst_info: str,
    product_zh: str,
    product_en: str,
    user_pains: str,
    user_tech: str,
    voc_n: int,
    search_n: int,
    pain_threshold: float,
    top_n: int,
) -> str:
    if lang == "zh":
        return f"""# 《创新分析报告》
## {product_name}

**报告在线访问地址：{report_url}**

## 报告基本信息

| 项目 | 内容 |
|------|------|
| 产品名称 | {product_name} |
| 产品描述 | {product_description} |
| 用户输入痛点 | {user_pains} |
| 用户输入技术创新 | {user_tech} |
| 目标市场 | {target_markets} |
| 目标用户 | {target_users} |
| 相关技术经验 | {tech_experience} |
| 预估研发预算 | {estimated_budget} |
| 中文检索词 | {product_zh} |
| 英文检索词 | {product_en} |
| VOC 粘贴条数 | {voc_n} |
| 网页检索条数 | {search_n} |
| 分析框架 | Desirability / Viability / Feasibility |
| 痛点纳入阈值 P | {pain_threshold:g} |
| 至少输出机会数 | Top {top_n} |
| 报告日期 | {current_date} |
| 分析人 | {analyst_info} |

---
"""
    return f"""# Innovation Analysis Report
## {product_name}

**Online report URL: {report_url}**

## Report basics

| Item | Content |
|------|------|
| Product name | {product_name} |
| Description | {product_description} |
| User-stated pain points | {user_pains} |
| User-stated technical innovations | {user_tech} |
| Target markets | {target_markets} |
| Target users | {target_users} |
| Relevant tech experience | {tech_experience} |
| Estimated R&D budget | {estimated_budget} |
| Chinese search terms | {product_zh} |
| English search terms | {product_en} |
| Pasted VOC items | {voc_n} |
| Web VOC items | {search_n} |
| Framework | Desirability / Viability / Feasibility |
| Pain inclusion threshold P | {pain_threshold:g} |
| Minimum opportunities | Top {top_n} |
| Report date | {current_date} |
| Analyst | {analyst_info} |

---
"""


def build_voc_excel_bytes(
    *,
    lang: str,
    pasted: Dict[str, Any],
    search_payload: Dict[str, Any],
    tech_payload: Dict[str, Any] | None = None,
    claims: List[Dict[str, str]] | None = None,
    user_pains: List[str] | None = None,
    user_tech: List[str] | None = None,
    markets: List[str],
    meta: Dict[str, Any],
    evidence_review: Dict[str, Any] | None = None,
) -> bytes:
    import pandas as pd

    voc_cols = ["id", "evidence_id", "source", "market", "markets", "query_lang", "channel", "content_type", "title", "text", "url", "query",
                "canonical_url", "query_ids", "hypothesis_ids", "review_status", "relevant", "retrieved_at", "evidence_unit"]
    paste_rows = []
    for i, item in enumerate(pasted.get("items") or [], start=1):
        paste_rows.append(
            {
                "id": i,
                "source": "paste",
                "market": "",
                "query_lang": "",
                "channel": item.get("channel") or "",
                "content_type": "user_paste",
                "title": "",
                "text": item.get("text") or "",
                "url": "",
                "query": "",
            }
        )
    web_rows = []
    for i, hit in enumerate(search_payload.get("hits") or [], start=1):
        web_rows.append(
            {
                "id": i,
                "source": "web_search",
                "market": hit.get("market") or "",
                "query_lang": hit.get("query_lang") or "",
                "channel": hit.get("platform") or "",
                "content_type": hit.get("content_type") or "",
                "title": hit.get("title") or "",
                "text": hit.get("snippet") or "",
                "url": hit.get("url") or "",
                "query": hit.get("query") or "",
                **{key: (json.dumps(hit.get(key), ensure_ascii=False) if isinstance(hit.get(key), list) else hit.get(key))
                   for key in ("evidence_id", "markets", "canonical_url", "query_ids", "hypothesis_ids", "review_status", "relevant", "retrieved_at", "evidence_unit")},
            }
        )
    tech_rows = []
    for i, hit in enumerate((tech_payload or {}).get("hits") or [], start=1):
        tech_rows.append(
            {
                "id": i,
                "source": hit.get("purpose") or "tech_search",
                "market": hit.get("market") or "",
                "query_lang": hit.get("query_lang") or "",
                "channel": hit.get("platform") or "",
                "content_type": hit.get("content_type") or "",
                "title": hit.get("title") or "",
                "text": hit.get("snippet") or "",
                "url": hit.get("url") or "",
                "query": hit.get("query") or "",
            }
        )
    claim_rows = []
    for i, claim in enumerate(claims or [], start=1):
        claim_rows.append(
            {
                "id": i,
                "kind": claim.get("kind") or "",
                "text": claim.get("text") or "",
                "terms_zh": claim.get("terms_zh") or "",
                "terms_en": claim.get("terms_en") or "",
            }
        )
    all_rows = paste_rows + [
        {**row, "id": len(paste_rows) + i} for i, row in enumerate(web_rows, start=1)
    ] + [
        {**row, "id": len(paste_rows) + len(web_rows) + i} for i, row in enumerate(tech_rows, start=1)
    ]
    channel_rows = []
    for market in markets:
        from voc_web_search import MARKET_PROFILES, normalize_market_key

        profile = MARKET_PROFILES[normalize_market_key(market)]
        key = "info_channels_zh" if lang == "zh" else "info_channels_en"
        for ch in profile.get(key) or []:
            channel_rows.append({"market": market, "information_channel": ch})

    method = {
        "item": [
            "P formula",
            "F",
            "S",
            "U",
            "W",
            "threshold",
            "top_n",
            "inclusion_rule",
            "Desirability",
            "Viability V",
            "Feasibility T",
        ],
        "value": [
            "P=0.3F+0.3S+0.2U+0.2W",
            "Frequency 1-10",
            "Severity 1-10",
            "Unmet need 1-10",
            "Willingness to pay 1-10",
            meta.get("pain_threshold"),
            meta.get("top_n"),
            "Top N plus all P>=threshold",
            "Pain priority P and VOC evidence",
            "V=0.4W+0.3reach/channel+0.3 unit economics",
            "T=0.4 tech readiness+0.3 IP white space+0.3 vs competitors",
        ],
    }
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(all_rows, columns=voc_cols).to_excel(writer, index=False, sheet_name="VOC_database")
        pd.DataFrame(paste_rows, columns=voc_cols).to_excel(writer, index=False, sheet_name="VOC_pasted")
        pd.DataFrame(web_rows, columns=voc_cols).to_excel(writer, index=False, sheet_name="VOC_web_search")
        pd.DataFrame(tech_rows, columns=voc_cols).to_excel(writer, index=False, sheet_name="Patents_competitors")
        pd.DataFrame(claim_rows or [{"id": "", "kind": "", "text": "", "terms_zh": "", "terms_en": ""}]).to_excel(
            writer, index=False, sheet_name="User_claims"
        )
        pd.DataFrame(
            [{"id": i, "user_stated_pain": p} for i, p in enumerate(user_pains or [], start=1)]
            or [{"id": "", "user_stated_pain": ""}]
        ).to_excel(writer, index=False, sheet_name="User_stated_pains")
        pd.DataFrame(
            [{"id": i, "user_stated_tech": t} for i, t in enumerate(user_tech or [], start=1)]
            or [{"id": "", "user_stated_tech": ""}]
        ).to_excel(writer, index=False, sheet_name="User_stated_tech")
        pd.DataFrame(channel_rows or [{"market": "", "information_channel": ""}]).to_excel(
            writer, index=False, sheet_name="Info_channels"
        )
        pd.DataFrame(method).to_excel(writer, index=False, sheet_name="Scoring_method")
        pd.DataFrame(search_payload.get("query_log") or []).to_excel(writer, index=False, sheet_name="Search_queries")
        pd.DataFrame(search_payload.get("pain_terms") or []).to_excel(writer, index=False, sheet_name="Pain_search_terms")
        pd.DataFrame(source_coverage(search_payload)).to_excel(writer, index=False, sheet_name="Source_coverage")
        if evidence_review is not None:
            pd.DataFrame(hypothesis_coverage(search_payload, evidence_review)).to_excel(writer, index=False, sheet_name="Pain_review")
            pd.DataFrame(evidence_review["links"]).to_excel(writer, index=False, sheet_name="Pain_evidence_links")
            pd.DataFrame(evidence_review["discoveries"]).to_excel(writer, index=False, sheet_name="Discovered_pains")
            pd.DataFrame(evidence_review["review_errors"]).to_excel(writer, index=False, sheet_name="Review_errors")
            pd.DataFrame([{
                **{key: evidence_review[key] for key in ("retrieved_n", "reviewed_n", "relevant_n", "unreviewed_n")},
                "counting_unit": "canonical search-result document; not independent customers",
                "evidence_scope": "title and search snippet only; private groups/comments not accessed",
            }]).to_excel(writer, index=False, sheet_name="Evidence_counts")
    buf.seek(0)
    return buf.getvalue()


def render_evidence_panel(payload: Dict[str, Any], review: Dict[str, Any] | None, lang: str) -> None:
    """Expose search results even when report generation or batch review fails."""
    import pandas as pd

    zh = lang == "zh"
    st.markdown("### 检索覆盖与痛点证据" if zh else "### Search coverage and pain evidence")
    st.caption("这里的条数是去重网页/搜索摘要，不是独立用户或完整评论数。公开社交内容可能无法被搜索引擎索引。"
               if zh else "Counts are unique web documents/search snippets, not independent customers or full reviews. Public social content may not be indexed.")
    a, b, c = st.columns(3)
    a.metric("去重网页" if zh else "Unique documents", payload.get("n", 0))
    b.metric("已核对摘要" if zh else "Reviewed snippets", review["reviewed_n"] if review else 0)
    c.metric("相关网页 N" if zh else "Relevant documents N", review["relevant_n"] if review else 0)
    if review and review["unreviewed_n"]:
        st.warning((f'{review["unreviewed_n"]} 条摘要未完成核对，已在 Excel 标明；不能当作已验证。' if zh else
                    f'{review["unreviewed_n"]} snippets could not be reviewed; see Excel. They are not verified evidence.'))
    if payload.get("errors"):
        st.warning(f'{len(payload["errors"])} ' + ("条检索请求失败，详情见检索日志。" if zh else "search requests failed; see the query log."))
    if review:
        st.markdown("#### 输入痛点逐项核对" if zh else "#### Every input pain")
        st.dataframe(pd.DataFrame(hypothesis_coverage(payload, review)), use_container_width=True, hide_index=True)
        with st.expander("检索发现的新痛点" if zh else "New pains discovered", expanded=True):
            st.dataframe(pd.DataFrame(review["discoveries"]), use_container_width=True, hide_index=True)
        with st.expander("痛点原文与证据链接" if zh else "Pain excerpts and evidence links"):
            st.dataframe(pd.DataFrame(review["links"]), use_container_width=True, hide_index=True)
    with st.expander("各市场和来源的实际覆盖（含零结果）" if zh else "Market/source coverage (including zero results)", expanded=True):
        st.dataframe(pd.DataFrame(source_coverage(payload)), use_container_width=True, hide_index=True)
    with st.expander("所有检索结果与核对状态" if zh else "All retrieved documents and review status"):
        st.dataframe(pd.DataFrame(payload.get("hits", [])), use_container_width=True, hide_index=True)
    with st.expander("中英文痛点检索词与查询日志" if zh else "Bilingual pain terms and query log"):
        st.dataframe(pd.DataFrame(payload.get("pain_terms", [])), use_container_width=True, hide_index=True)
        st.dataframe(pd.DataFrame(payload.get("query_log", [])), use_container_width=True, hide_index=True)
    excel_bytes = st.session_state.get("innovation_voc_excel")
    if excel_bytes:
        st.download_button("下载完整证据与核对 Excel" if zh else "Download complete evidence and audit Excel",
                           data=excel_bytes, file_name="Innovation_VOC_evidence.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="inn_evidence_download")


# Bump when the product default language policy changes so stale zh session/URL prefs reset.
LANG_POLICY = "en_default_v2"


def set_app_language(lang: str, *, user_choice: bool = False) -> None:
    if lang not in ("zh", "en"):
        lang = "en"
    st.session_state.lang = lang
    st.query_params["lang"] = lang
    # Any explicit set (button or init after migration) stamps the policy so we do not thrash.
    if user_choice or st.session_state.get("sbd_lang_policy") != LANG_POLICY:
        st.session_state.sbd_lang_policy = LANG_POLICY


def ensure_english_default_language() -> None:
    """Force English once when upgrading from Chinese-default builds or stale lang prefs.

    Old Streamlit sessions and ?lang=zh URLs kept Chinese after the default flipped to English.
    A one-time policy bump resets those; after that, an explicit 中文 click is respected.
    """
    if st.session_state.get("sbd_lang_policy") == LANG_POLICY:
        if st.session_state.get("lang") not in ("zh", "en"):
            set_app_language("en")
        return
    # Ignore stale query/session Chinese from pre-English-default deploys.
    set_app_language("en", user_choice=False)
    st.session_state.sbd_lang_policy = LANG_POLICY


def _title_html(label: str) -> str:
    return (
        f'<div style="display:flex;align-items:center;gap:12px;margin:0 0 0.6rem 0;">'
        f'<span style="display:inline-block;width:28px;height:28px;border-radius:8px;'
        f'background:{ICON_COLOR};flex-shrink:0;"></span>'
        f'<h1 style="margin:0;font-size:1.75rem;">{label}</h1></div>'
    )


def render_innovation_app(*, embedded: bool = False) -> None:
    lang = st.session_state.get("lang", "en")
    if lang not in TEXTS:
        lang = "en"
        st.session_state.lang = lang
    t = TEXTS[lang]
    api_key, base_url, model = _ai_config()
    username = st.session_state.get("username") or (
        (st.session_state.get("user_email") or "User").split("@")[0]
    )
    portal_url = _secret("APP_BASE_URL", default=PORTAL_HOME_URL)

    with st.sidebar:
        render_enterprise_sidebar_brand()
        st.markdown(f"### 👤 {username}")
        if not is_enterprise_user():
            remaining = get_remaining_trials(st.session_state.get("user_id") or "")
            if remaining == -1:
                st.info("🎫 剩余免费次数: ∞ (专业版)" if lang == "zh" else "🎫 Remaining trials: ∞ (Pro)")
            else:
                st.info(
                    f"🎫 剩余免费次数: {remaining}" if lang == "zh" else f"🎫 Remaining trials: {remaining}"
                )
        st.markdown("---")
        st.markdown(f"## {t['sidebar_title']}")
        st.markdown(t["sidebar_how"])
        st.markdown("---")
        analyst_name = st.text_input(t["analyst_name_label"], placeholder=t["analyst_name_ph"], key="inn_analyst_name")
        analyst_title = st.text_input(t["analyst_title_label"], placeholder=t["analyst_title_ph"], key="inn_analyst_title")
        if analyst_name:
            st.markdown(f"**{t['analyst_name_label']}: {analyst_name}**")
            if analyst_title:
                st.markdown(f"_{analyst_title}_")
        else:
            st.caption(t["analyst_name_ph"])
        st.markdown("---")
        st.markdown(f"**{t['api_status']}**")
        if api_key:
            st.success(t["api_configured"])
            st.caption(f"{model} · {base_url}")
        else:
            st.error(t["api_not_configured"])
        st.markdown("---")
        if st.session_state.get("sbd_shell"):
            if st.button(
                "退出登录" if lang == "zh" else "Log out",
                key="sbd_logout_sidebar",
                use_container_width=True,
            ):
                st.session_state["_sbd_logout"] = True
                st.rerun()
            with st.expander("修改密码" if lang == "zh" else "Change password"):
                new_pw = st.text_input(
                    "新密码" if lang == "zh" else "New password",
                    type="password",
                    key="sbd_new_pw",
                )
                new_pw2 = st.text_input(
                    "确认新密码" if lang == "zh" else "Confirm new password",
                    type="password",
                    key="sbd_new_pw2",
                )
                if st.button("保存密码" if lang == "zh" else "Save password", key="sbd_save_pw"):
                    st.session_state["_sbd_change_pw"] = (new_pw or "", new_pw2 or "")
                    st.rerun()
        else:
            st.link_button(t["return_portal"], portal_url, use_container_width=True)

    if not st.session_state.get("sbd_shell"):
        col1, col2, col3 = st.columns([8, 1, 1])
        with col2:
            if st.button("中文", key="zh_btn", type="primary"):
                set_app_language("zh", user_choice=True)
                st.rerun()
        with col3:
            if st.button("English", key="en_btn", type="primary"):
                set_app_language("en", user_choice=True)
                st.rerun()

    render_enterprise_main_brand()
    st.markdown(_title_html(t["title"]), unsafe_allow_html=True)
    st.caption(t["input_lang_hint"])
    st.caption(
        "美国市场覆盖零售评论、论坛、视频、测评媒体、投诉及公开社交内容；痛点将中英文互查。LINE 等仅检索可公开索引页面。"
        if lang == "zh" else
        "US search covers retail reviews, forums, video, editorial reviews, complaints and indexed public social pages. Each pain is searched in Chinese and English; LINE/private groups are not directly accessed."
    )

    st.markdown(f"### {t['input_title']}")
    col1, col2 = st.columns(2)
    with col1:
        st.markdown(f"#### {t['basic_info']}")
        product_name = st.text_input(t["product_name"], placeholder=t["product_name_ph"], key="inn_product_name")
        product_description = st.text_area(t["product_desc"], placeholder=t["product_desc_ph"], height=80, key="inn_product_desc")
        st.markdown(f"**{t['target_markets']}**")
        # SBD is US-led: default to United States (English UI) or 美国 (Chinese UI).
        us_default = "United States" if lang == "en" else "美国"
        market_default = [us_default] if us_default in t["market_options"] else [t["market_options"][0]]
        selected_markets = st.multiselect(
            t["target_markets"],
            options=t["market_options"],
            default=market_default,
            label_visibility="collapsed",
            key="inn_markets_v2",
        )
        custom_market = st.text_input(t["custom_market"], key="inn_custom_market")
        target_users = st.text_input(t["target_users"], placeholder=t["target_users_ph"], key="inn_target_users")
    with col2:
        st.markdown(f"#### {t['market_channel']}")
        channel_status = st.selectbox(t["channel_status"], options=t["channel_options"], key="inn_channel_status")
        channel_detail = st.text_area(t["channel_detail"], placeholder=t["channel_detail_ph"], height=80, key="inn_channel_detail")
        brand_status = st.selectbox(t["brand_status"], options=t["brand_options"], key="inn_brand_status")

    col_pain, col_tech_in = st.columns(2)
    with col_pain:
        st.markdown(f"#### {t['user_pains']}")
        st.caption(t["user_pains_caption"])
        user_pains_raw = st.text_area(t["user_pains"], label_visibility="collapsed", placeholder=t["user_pains_ph"], height=120, key="inn_user_pains")
    with col_tech_in:
        st.markdown(f"#### {t['user_tech']}")
        st.caption(t["user_tech_caption"])
        user_tech_raw = st.text_area(t["user_tech"], label_visibility="collapsed", placeholder=t["user_tech_ph"], height=120, key="inn_user_tech")

    st.markdown(f"#### {t['tech_capability']}")
    col3, col4 = st.columns(2)
    with col3:
        tech_experience = st.text_area(t["tech_experience_label"], placeholder=t["tech_experience_ph"], height=80, key="inn_tech")
    with col4:
        dev_stage = st.selectbox(t["dev_stage"], options=t["stage_options"], key="inn_stage")

    st.markdown(f"#### {t['business_goals']}")
    col5, col6 = st.columns(2)
    with col5:
        estimated_budget = st.text_input(t["estimated_budget_label"], placeholder=t["estimated_budget_ph"], key="inn_budget")
    with col6:
        sales_target = st.text_input(t["sales_target"], placeholder=t["sales_target_ph"], key="inn_sales")

    st.markdown(f"#### {t['other_info']}")
    additional_info = st.text_area(t["other_info"], label_visibility="collapsed", placeholder=t["other_ph"], height=80, key="inn_other")

    st.markdown(f"#### {t['pain_threshold_label']}")
    st.caption(t["pain_threshold_help"])
    col_th, col_n = st.columns(2)
    with col_th:
        pain_threshold = st.slider(
            t["pain_threshold_label"],
            min_value=1.0,
            max_value=10.0,
            value=1.0,
            step=0.5,
            key="inn_pain_threshold",
            label_visibility="collapsed",
        )
    with col_n:
        top_n = st.number_input(t["top_n_label"], min_value=5, max_value=30, value=10, step=1, key="inn_top_n")

    parsed_voc = parse_voc_paste("")

    st.markdown("---")
    submitted = st.button(t["submit_btn"], type="primary", use_container_width=True, key="inn_submit")
    progress_slot = st.empty()

    if submitted:
        if not product_name:
            st.error(t["product_name_missing"])
        elif not api_key:
            st.error(t["api_key_missing"])
        else:
            user_id = st.session_state.get("user_id") or ""
            allowed, _remaining, error_msg = consume_trial(str(user_id)) if user_id else (True, 0, "")
            if not allowed:
                st.error(error_msg)
            else:
                progress = progress_slot.progress(0, text=t["progress_preparing"])
                for stale_key in ("innovation_report", "innovation_search_payload", "innovation_evidence_review", "innovation_voc_excel", "innovation_method"):
                    st.session_state.pop(stale_key, None)
                try:
                    markets = list(selected_markets)
                    if custom_market.strip():
                        markets.extend([m.strip() for m in custom_market.split(",") if m.strip()])
                    if analyst_name:
                        analyst_info = f"{analyst_name} ({analyst_title})" if analyst_title else analyst_name
                    else:
                        analyst_info = "创新分析师" if lang == "zh" else "Innovation analyst"

                    user_pain_items = split_user_items(user_pains_raw)
                    user_tech_items = split_user_items(user_tech_raw)
                    desc_for_expand = "\n".join(
                        [
                            product_description or "",
                            "PAINS:\n" + "\n".join(user_pain_items),
                            "TECH:\n" + "\n".join(user_tech_items),
                        ]
                    )
                    product_zh, product_en, claims = expand_bilingual_terms(
                        product_name, desc_for_expand, api_key, base_url, model
                    )
                    existing = {(c.get("text") or "").strip().lower() for c in claims}
                    for item in user_tech_items:
                        if item.lower() not in existing:
                            has_cjk = bool(re.search(r"[\u4e00-\u9fff]", item))
                            has_en = bool(re.search(r"[A-Za-z]{3,}", item))
                            claims.append(
                                {
                                    "text": item,
                                    "kind": "tech_innovation",
                                    "terms_zh": item if has_cjk else "",
                                    "terms_en": item if has_en else item,
                                }
                            )
                            existing.add(item.lower())
                    progress.progress(20, text=t["progress_search"])
                    pain_terms = expand_pain_terms(
                        user_pain_items,
                        lambda p: _call_llm(p, api_key, base_url, model, max_tokens=4000, temperature=0.1),
                    )
                    search_payload = search_all_markets(
                        markets, product_zh, product_en, extra_terms=user_pain_items, pain_terms=pain_terms,
                        on_progress=lambda done, total: progress.progress(
                            20 + int(15 * done / max(1, total)),
                            text=(f"中英文检索 {done}/{total}" if lang == "zh" else f"Bilingual search {done}/{total}")),
                    )
                    st.session_state.innovation_search_payload = search_payload
                    # Save evidence before AI review so it remains downloadable if AI fails.
                    st.session_state.innovation_voc_excel = build_voc_excel_bytes(
                        lang=lang, pasted=parsed_voc, search_payload=search_payload, user_pains=user_pain_items,
                        user_tech=user_tech_items, markets=markets, meta={"pain_threshold": float(pain_threshold), "top_n": int(top_n)},
                    )
                    evidence_review = review_evidence(
                        search_payload, pain_terms, product_name, target_users,
                        lambda p: _call_llm(p, api_key, base_url, model, max_tokens=9000, temperature=0.1),
                        on_progress=lambda done, total: progress.progress(
                            35 + int(15 * done / max(1, total)),
                            text=(f"分批核对摘要 {done}/{total}" if lang == "zh" else f"Reviewing snippet batches {done}/{total}")),
                    )
                    st.session_state.innovation_evidence_review = evidence_review
                    st.session_state.innovation_voc_excel = build_voc_excel_bytes(
                        lang=lang, pasted=parsed_voc, search_payload=search_payload, user_pains=user_pain_items,
                        user_tech=user_tech_items, markets=markets, meta={"pain_threshold": float(pain_threshold), "top_n": int(top_n)},
                        evidence_review=evidence_review,
                    )
                    progress.progress(50, text=t["progress_search"])
                    tech_payload = search_patents_and_competitors(product_zh, product_en, claims)
                    voc_block = voc_block_for_prompt(parsed_voc, lang)
                    search_block = review_prompt_block(search_payload, evidence_review)
                    tech_block = format_tech_block(tech_payload, claims, lang)
                    channel_guide = format_channel_guide(markets, lang)
                    template = REPORT_PROMPT_ZH if lang == "zh" else REPORT_PROMPT_EN
                    missing = "未提供" if lang == "zh" else "Not provided"
                    pains_text = format_numbered_items(user_pain_items, missing)
                    tech_text = format_numbered_items(user_tech_items, missing)
                    prompt = (
                        template.format(
                            product_name=product_name,
                            product_zh=product_zh,
                            product_en=product_en,
                            product_description=product_description or missing,
                            user_pains=pains_text,
                            user_tech_innovations=tech_text,
                            target_markets=", ".join(markets) or missing,
                            target_users=target_users or missing,
                            channel_status=channel_status,
                            channel_detail=channel_detail or missing,
                            brand_status=brand_status,
                            tech_experience=tech_experience or missing,
                            estimated_budget=estimated_budget or missing,
                            dev_stage=dev_stage,
                            sales_target=sales_target or missing,
                            additional_info=additional_info or missing,
                            voc_n=parsed_voc["n"],
                            search_n=evidence_review["relevant_n"],
                            voc_channel_counts=json.dumps(parsed_voc["by_channel"], ensure_ascii=False),
                            pain_threshold=pain_threshold,
                            top_n=int(top_n),
                        )
                        .replace("<<<VOC_BLOCK>>>", voc_block)
                        .replace("<<<SEARCH_BLOCK>>>", search_block)
                        .replace("<<<SCORE_RUBRIC>>>", score_rubric_markdown(lang, evidence_review["relevant_n"]))
                        .replace("<<<TECH_BLOCK>>>", tech_block)
                        .replace("<<<CHANNEL_GUIDE>>>", channel_guide)
                    )
                    progress.progress(55, text=t["progress_analyzing"])
                    body = _call_llm(prompt, api_key, base_url, model)
                    if not body.strip():
                        raise ValueError("AI returned an empty report; search evidence is available below.")
                    progress.progress(85, text=t["progress_finishing"])
                    if lang == "zh":
                        current_date = datetime.now().strftime("%Y年%m月%d日")
                    else:
                        current_date = datetime.now().strftime("%B %d, %Y")
                    body = body.replace("{{CURRENT_DATE}}", current_date)
                    body = body.replace("{{{{CURRENT_DATE}}}}", current_date)
                    body = body.replace("{{ANALYST_INFO}}", analyst_info)
                    body = body.replace("{{{{ANALYST_INFO}}}}", analyst_info)
                    body = re.sub(r"\*+", "", body)
                    report_url = _secret("APP_BASE_URL", default="https://techlife-app.streamlit.app")
                    header = report_header_markdown(
                        lang=lang,
                        product_name=product_name,
                        product_description=product_description or missing,
                        user_pains="；".join(user_pain_items) if user_pain_items else missing,
                        user_tech="；".join(user_tech_items) if user_tech_items else missing,
                        target_markets=", ".join(markets) or missing,
                        target_users=target_users or missing,
                        tech_experience=tech_experience or missing,
                        estimated_budget=estimated_budget or missing,
                        report_url=report_url,
                        current_date=current_date,
                        analyst_info=analyst_info,
                        product_zh=product_zh,
                        product_en=product_en,
                        voc_n=parsed_voc["n"],
                        search_n=int(search_payload.get("n") or 0),
                        pain_threshold=float(pain_threshold),
                        top_n=int(top_n),
                    )
                    method = scoring_method_markdown(
                        lang, float(pain_threshold), int(top_n), evidence_review["relevant_n"]
                    )
                    report = header + "\n---\n\n" + evidence_summary_markdown(search_payload, evidence_review, lang) + "\n\n---\n\n" + body.lstrip()
                    st.session_state.innovation_report = report
                    st.session_state.innovation_report_lang = lang
                    st.session_state.innovation_product_name = product_name
                    st.session_state.innovation_search_n = search_payload.get("n", 0)
                    st.session_state.innovation_method = method
                    st.session_state.innovation_voc_excel = build_voc_excel_bytes(
                        lang=lang,
                        pasted=parsed_voc,
                        search_payload=search_payload,
                        tech_payload=tech_payload,
                        claims=claims,
                        user_pains=user_pain_items,
                        user_tech=user_tech_items,
                        markets=markets,
                        meta={"pain_threshold": float(pain_threshold), "top_n": int(top_n)},
                        evidence_review=evidence_review,
                    )
                    progress.progress(100, text=t["generating"])
                    progress_slot.empty()
                except Exception as exc:
                    progress_slot.empty()
                    st.error(f"{t['error_prefix']}{exc}")

    search_payload = st.session_state.get("innovation_search_payload")
    if search_payload is not None:
        render_evidence_panel(search_payload, st.session_state.get("innovation_evidence_review"), lang)
    report = st.session_state.get("innovation_report")
    if report:
        report_lang = st.session_state.get("innovation_report_lang")
        if report_lang and report_lang != lang:
            st.warning(
                "当前报告按生成时的界面语言撰写。切换中/英文后请重新分析以得到对应语言报告。"
                if lang == "zh"
                else "This report was written in the UI language at generation time. Re-run analysis after switching Chinese/English."
            )
        search_n = st.session_state.get("innovation_search_n")
        if search_n is not None:
            st.caption(
                f"去重检索网页 {search_n} 条；有效核对范围与分母 N 见上方证据面板。"
                if lang == "zh"
                else f"Unique retrieved documents: {search_n}; review coverage and denominator N are shown in the evidence panel."
            )
        st.markdown("---")
        st.markdown(report)
        method = st.session_state.get("innovation_method") or ""
        if method:
            with st.expander(t["method_title"], expanded=False):
                st.markdown(method)
        st.markdown("---")
        st.markdown(f"### {t['download_section']}")
        fname = st.session_state.get("innovation_product_name") or "innovation"
        safe_name = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", fname)
        dl1, dl2 = st.columns(2)
        with dl1:
            try:
                doc = markdown_to_docx(report + "\n\n## " + t["method_title"] + "\n\n" + (method or ""), lang)
                buf = BytesIO()
                doc.save(buf)
                buf.seek(0)
                st.download_button(
                    t["download_btn"],
                    data=buf,
                    file_name=f"{safe_name}_Innovation_Analysis.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    key="inn_dl_docx",
                    use_container_width=True,
                )
            except Exception:
                st.caption("Word 导出需要 python-docx" if lang == "zh" else "Word export requires python-docx")
        with dl2:
            excel_bytes = st.session_state.get("innovation_voc_excel")
            if excel_bytes:
                st.download_button(
                    t["download_excel"],
                    data=excel_bytes,
                    file_name=f"{safe_name}_VOC_database.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key="inn_dl_xlsx",
                    use_container_width=True,
                )
        if st.button(t["clear_btn"], key="inn_clear"):
            st.session_state.innovation_report = None
            st.session_state.innovation_voc_excel = None
            st.session_state.innovation_method = None
            st.session_state.pop("innovation_search_payload", None)
            st.session_state.pop("innovation_evidence_review", None)
            st.rerun()
    else:
        st.caption(t["footer"])


def run_standalone() -> None:
    """Standalone Streamlit Cloud entry, same SSO pattern as Product Feasibility."""
    try:
        st.set_page_config(page_title="Innovation Assessment", page_icon="🔹", layout="wide")
    except Exception:
        pass
    from subscription_utils import require_portal_user

    ensure_enterprise_session_defaults()
    user = require_portal_user()
    st.session_state.user_id = user["user_id"]
    st.session_state.user_email = user.get("email") or ""
    if st.session_state.user_email and "@" in st.session_state.user_email:
        st.session_state.username = st.session_state.user_email.split("@")[0]
    else:
        st.session_state.username = st.session_state.get("username") or "User"
    ensure_english_default_language()
    if "lang" not in st.session_state or st.session_state.lang not in ("zh", "en"):
        set_app_language(user.get("lang") or "en")
    if user.get("organization_id"):
        st.session_state.organization_id = user["organization_id"]
    st.session_state.trials_left = user.get("trials_left", 0)
    url, headers = _supabase_config()
    if url and headers.get("apikey"):
        load_enterprise_branding(url, headers)
    render_innovation_app(embedded=False)


if __name__ == "__main__":
    raise SystemExit("Run app.py (SBD Innovation Assessment), not assessment.py.")
