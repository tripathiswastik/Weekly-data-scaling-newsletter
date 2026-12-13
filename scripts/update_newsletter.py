"""Grounded daily edition generator for Data, at Scale (Weekly-data-scaling-newsletter)."""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

IST_TZ = dt.timezone(dt.timedelta(hours=5, minutes=30))

ARXIV_QUERY = (
    "(cat:cs.LG OR cat:cs.CL OR cat:cs.AI) AND "
    '(scaling OR "training data" OR pretraining OR dataset OR synthetic)'
)
ARXIV_API_URL = (
    "https://export.arxiv.org/api/query?"
    + urllib.parse.urlencode(
        {
            "search_query": ARXIV_QUERY,
            "start": 0,
            "max_results": 10,
            "sortBy": "submittedDate",
            "sortOrder": "descending",
        }
    )
)
ISSUE_START_DATE = dt.date(2026, 11, 2)
DEFAULT_INDEX_PATH = Path(__file__).resolve().parents[1] / "index.html"
_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}
_GITHUB_URL_RE = re.compile(r"https?://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


def normalize_arxiv_url(url: str) -> str:
    """Normalize an arXiv abs URL (https, without trailing vN version suffix)."""
    clean = url.strip().replace("http://", "https://")
    clean = re.sub(r"(arxiv\.org/abs/[^/?#]+?)v\d+$", r"\1", clean)
    return clean.rstrip("/")


def parse_arxiv_feed(xml_text: str) -> List[Dict[str, Any]]:
    """Parse Atom XML returned by export.arxiv.org into grounded paper dicts."""
    root = ET.fromstring(xml_text)
    papers: List[Dict[str, Any]] = []
    for entry in root.findall("atom:entry", _ATOM_NS):
        raw_id = (entry.findtext("atom:id", default="", namespaces=_ATOM_NS) or "").strip()
        title = " ".join((entry.findtext("atom:title", default="", namespaces=_ATOM_NS) or "").split())
        summary = " ".join((entry.findtext("atom:summary", default="", namespaces=_ATOM_NS) or "").split())
        published = (entry.findtext("atom:published", default="", namespaces=_ATOM_NS) or "").strip()
        authors = [
            " ".join((a.findtext("atom:name", default="", namespaces=_ATOM_NS) or "").split())
            for a in entry.findall("atom:author", _ATOM_NS)
        ]
        if not raw_id or not title:
            continue
        url = normalize_arxiv_url(raw_id)
        code_urls = [m.rstrip(".,);:") for m in _GITHUB_URL_RE.findall(summary)]
        papers.append(
            {
                "url": url,
                "title": title,
                "summary": summary,
                "published": published,
                "authors": [a for a in authors if a],
                "code_urls": code_urls,
            }
        )
    return papers


def fetch_arxiv_papers(url: str = ARXIV_API_URL, timeout: float = 20.0) -> List[Dict[str, Any]]:
    """Fetch recent data-scaling and pretraining papers from the arXiv Atom API."""
    req = urllib.request.Request(url, headers={"User-Agent": "DataAtScaleNewsletterBot/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        xml_text = resp.read().decode("utf-8")
    papers = parse_arxiv_feed(xml_text)
    if not papers:
        raise RuntimeError("arXiv feed returned zero valid entries.")
    return papers


def _http_post_json(
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
    timeout: float = 45.0,
) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")[:300]
        raise RuntimeError(f"HTTP {exc.code} from {url}: {body}") from exc


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def _build_prompt(papers: Sequence[Dict[str, Any]], edition_date: dt.date) -> str:
    papers_json = json.dumps(list(papers)[:6], indent=2)
    return (
        "You are the editor of 'Data, at Scale', a concise daily engineering brief on neural scaling laws, "
        "data quality vs. quantity, repetition, compute-optimal allocation, and data infrastructure.\n"
        f"Edition date: {edition_date.isoformat()}\n\n"
        "Using ONLY the verified arXiv papers below, pick the single most compelling paper as today's featured "
        "story and return STRICT JSON (no markdown fences) matching this exact schema:\n"
        "{\n"
        '  "primary_paper_url": "<exact url from papers list>",\n'
        '  "featured": {\n'
        '    "tag": "Today’s feature · <short category>",\n'
        '    "title": "<concise headline, <= 12 words>",\n'
        '    "dek": "<1-2 sentence deck>",\n'
        '    "lead_paragraph": "<opening paragraph>",\n'
        '    "sections": [\n'
        '      {"heading": "<subhead>", "paragraphs": ["<p1>", "<p2>"]},\n'
        '      {"heading": "<subhead>", "paragraphs": ["<p1>", "<p2>"]},\n'
        '      {"heading": "What the result does—and does not—say", "paragraphs": ["Evidence: ...", "Inference: ...", "Limits: ..."]}\n'
        "    ],\n"
        '    "takeaways": [\n'
        '      {"bold": "<short phrase>", "text": "<supporting detail>"}\n'
        "    ],\n"
        '    "close": "<1-2 sentence bottom-line takeaway>"\n'
        "  },\n"
        '  "supporting_cards": [\n'
        '    {"style": "small", "kicker": "01 / <TOPIC>", "title": "<title>", "body": "<2 sentences>", "why": "<1 sentence>", "link_text": "<text>", "link_url": "<exact url from papers list>"},\n'
        '    {"style": "small", "kicker": "02 / <TOPIC>", "title": "<title>", "body": "<2 sentences>", "why": "<1 sentence>", "link_text": "<text>", "link_url": "<exact url from papers list or verified code_url>"},\n'
        '    {"style": "wide", "kicker": "After review · what to validate", "title": "<title>", "body": "<2 sentences>", "why": "<1 sentence>", "link_text": "", "link_url": ""}\n'
        "  ],\n"
        '  "quotes": [\n'
        '    {"tag": "Quote 01 · arXiv brief", "quote": "<concise paraphrase or short abstract phrase>", "citation": "<Authors, Paper Title>", "paper_url": "<exact url from papers list>", "why": "<1 sentence>"},\n'
        '    {"tag": "Quote 02 · arXiv brief", "quote": "<concise paraphrase or short abstract phrase>", "citation": "<Authors, Paper Title>", "paper_url": "<exact url from papers list>", "why": "<1 sentence>"}\n'
        "  ],\n"
        '  "mcq": {\n'
        '    "question": "<1 comprehension question on today’s featured paper>",\n'
        '    "options": ["<option A>", "<option B>", "<option C>"],\n'
        '    "correct_index": 1,\n'
        '    "correct_feedback": "<Correct. 1 sentence explanation>",\n'
        '    "incorrect_feedback": "<Not quite. 1 sentence explanation>"\n'
        "  },\n"
        '  "community": {\n'
        '    "description": "<1 sentence pointing readers to the primary paper or verified code_url>",\n'
        '    "link_text": "Read the primary paper ↗",\n'
        '    "link_url": "<exact url or verified code_url from papers list>"\n'
        "  }\n"
        "}\n\n"
        f"Verified Papers:\n{papers_json}"
    )


def _call_gemini(prompt: str, api_key: str) -> Dict[str, Any]:
    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    data = _http_post_json(
        url,
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        payload={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        },
    )
    parts = data["candidates"][0]["content"]["parts"]
    return _extract_json_object("".join(p.get("text", "") for p in parts))


def _call_openai_compat(url: str, model: str, api_key: str, prompt: str) -> Dict[str, Any]:
    data = _http_post_json(
        url,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "DataAtScaleNewsletterBot/1.0",
        },
        payload={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
        },
    )
    return _extract_json_object(data["choices"][0]["message"]["content"])


def generate_brief_json(
    papers: Sequence[Dict[str, Any]],
    edition_date: dt.date,
    env: Optional[Dict[str, str]] = None,
    callers: Optional[Dict[str, Callable[[str], Dict[str, Any]]]] = None,
) -> Tuple[Dict[str, Any], str]:
    """Call Gemini -> Groq -> OpenRouter free-tier APIs until one returns valid JSON."""
    environ = env if env is not None else dict(os.environ)
    prompt = _build_prompt(papers, edition_date)

    providers: List[Tuple[str, Optional[str], Callable[[str, str], Dict[str, Any]]]] = [
        ("gemini", environ.get("GEMINI_API_KEY"), lambda p, k: _call_gemini(p, k)),
        (
            "groq",
            environ.get("GROQ_API_KEY"),
            lambda p, k: _call_openai_compat(
                "https://api.groq.com/openai/v1/chat/completions",
                environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
                k,
                p,
            ),
        ),
        (
            "openrouter",
            environ.get("OPENROUTER_API_KEY"),
            lambda p, k: _call_openai_compat(
                "https://openrouter.ai/api/v1/chat/completions",
                environ.get("OPENROUTER_MODEL", "openrouter/free"),
                k,
                p,
            ),
        ),
    ]

    errors: List[str] = []
    for name, key, fn in providers:
        if callers and name in callers:
            try:
                return callers[name](prompt), name
            except Exception as exc:
                errors.append(f"{name}: {exc}")
            continue
        if not key or not key.strip():
            errors.append(f"{name}: key not configured")
            continue
        try:
            return fn(prompt, key.strip()), name
        except Exception as exc:
            errors.append(f"{name}: {exc}")

    raise RuntimeError("All newsletter LLM providers failed: " + "; ".join(errors))


def validate_brief(brief: Dict[str, Any], papers: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate brief schema and enforce that every cited URL is grounded in fetched papers."""
    allowed_arxiv: Set[str] = {normalize_arxiv_url(p["url"]) for p in papers}
    allowed_code: Set[str] = {u for p in papers for u in p.get("code_urls", [])}
    allowed_all = allowed_arxiv | allowed_code

    primary = normalize_arxiv_url(str(brief.get("primary_paper_url", "")))
    if primary not in allowed_arxiv:
        raise ValueError(f"Ungrounded primary_paper_url: {primary!r}")

    featured = brief.get("featured") or {}
    for key in ("tag", "title", "dek", "lead_paragraph", "close"):
        if not str(featured.get(key, "")).strip():
            raise ValueError(f"Missing featured.{key}")
    if not featured.get("sections") or not featured.get("takeaways"):
        raise ValueError("featured.sections and featured.takeaways must be non-empty")

    cards = brief.get("supporting_cards") or []
    if len(cards) != 3:
        raise ValueError("supporting_cards must contain exactly 3 items")
    for card in cards:
        raw_url = str(card.get("link_url", "")).strip()
        if raw_url:
            norm = normalize_arxiv_url(raw_url) if "arxiv.org" in raw_url else raw_url
            if norm not in allowed_all:
                raise ValueError(f"Ungrounded card link_url: {raw_url!r}")
            card["link_url"] = norm

    quotes = brief.get("quotes") or []
    if len(quotes) != 2:
        raise ValueError("quotes must contain exactly 2 items")
    for q in quotes:
        norm = normalize_arxiv_url(str(q.get("paper_url", "")))
        if norm not in allowed_arxiv:
            raise ValueError(f"Ungrounded quote paper_url: {q.get('paper_url')!r}")
        q["paper_url"] = norm

    mcq = brief.get("mcq") or {}
    options = mcq.get("options") or []
    idx = mcq.get("correct_index")
    if len(options) != 3 or not isinstance(idx, int) or idx not in (0, 1, 2):
        raise ValueError("mcq must have 3 options and correct_index in {0, 1, 2}")
    for key in ("question", "correct_feedback", "incorrect_feedback"):
        if not str(mcq.get(key, "")).strip():
            raise ValueError(f"Missing mcq.{key}")

    community = brief.get("community") or {}
    comm_url = str(community.get("link_url", "")).strip()
    norm_comm = normalize_arxiv_url(comm_url) if "arxiv.org" in comm_url else comm_url
    if norm_comm not in allowed_all:
        raise ValueError(f"Ungrounded community link_url: {comm_url!r}")
    community["link_url"] = norm_comm
    brief["primary_paper_url"] = primary
    return brief


def _esc(val: Any) -> str:
    return html.escape(str(val).strip(), quote=True)


def _render_editorial_html(brief: Dict[str, Any]) -> str:
    feat = brief["featured"]
    primary_url = _esc(brief["primary_paper_url"])

    sections_html: List[str] = []
    for sec in feat["sections"]:
        sections_html.append(f"        <h3>{_esc(sec['heading'])}</h3>")
        for para in sec.get("paragraphs", []):
            sections_html.append(f"        <p>{_esc(para)}</p>")

    takeaways_html = "\n".join(
        f"            <li><strong>{_esc(t['bold'])}</strong> {_esc(t['text'])}</li>"
        for t in feat["takeaways"]
    )

    cards_html: List[str] = []
    for card in brief["supporting_cards"]:
        style = "wide" if card.get("style") == "wide" else "small"
        badge_cls = "tag" if style == "wide" else "number"
        link_html = ""
        if card.get("link_url") and card.get("link_text"):
            link_html = (
                f'<p class="source"><a href="{_esc(card["link_url"])}">'
                f'{_esc(card["link_text"])}</a></p>'
            )
        cards_html.append(
            f'      <article class="card {style}"><span class="{badge_cls}">{_esc(card["kicker"])}</span>'
            f"<h2>{_esc(card['title'])}</h2><p>{_esc(card['body'])}</p>"
            f'<p class="why"><b>Why this matters:</b> {_esc(card["why"])}</p>{link_html}</article>'
        )

    quotes_html: List[str] = []
    for q in brief["quotes"]:
        quotes_html.append(
            f'      <article class="quote-card"><span class="tag">{_esc(q["tag"])}</span>'
            f'<blockquote>“{_esc(q["quote"])}”</blockquote>'
            f'<cite>— <a href="{_esc(q["paper_url"])}">{_esc(q["citation"])}</a></cite>'
            f'<p class="why"><b>Why this matters:</b> {_esc(q["why"])}</p></article>'
        )

    mcq = brief["mcq"]
    mcq_buttons = "\n".join(
        f'          <button class="mcq-option" type="button" '
        f'data-correct="{"true" if i == mcq["correct_index"] else "false"}" '
        f'aria-pressed="false">{_esc(opt)}</button>'
        for i, opt in enumerate(mcq["options"])
    )

    comm = brief["community"]
    return (
        '    <article class="feature-story" id="feature-story" aria-labelledby="feature-title">\n'
        '      <header class="story-head">\n'
        f'        <div class="story-meta"><span class="tag">{_esc(feat["tag"])}</span></div>\n'
        f'        <h2 id="feature-title">{_esc(feat["title"])}</h2>\n'
        f'        <p class="story-dek">{_esc(feat["dek"])}</p>\n'
        "      </header>\n"
        '      <div class="story-content">\n'
        f'        <p>{_esc(feat["lead_paragraph"])} (<a href="{primary_url}">Primary paper ↗</a>)</p>\n'
        + "\n".join(sections_html)
        + '\n        <section class="takeaway-box" aria-label="Bulleted breakdown">\n'
        "          <h3>Bulleted breakdown</h3>\n"
        "          <ul>\n"
        f"{takeaways_html}\n"
        "          </ul>\n"
        "        </section>\n"
        f'        <p class="story-close"><strong>The takeaway:</strong> {_esc(feat["close"])}</p>\n'
        "      </div>\n"
        "    </article>\n\n"
        '    <section class="grid" id="supporting-stories" aria-label="Supporting stories">\n'
        '      <h2 class="section-label">More signals from today’s research</h2>\n'
        + "\n".join(cards_html)
        + "\n    </section>\n\n"
        '    <section class="insights" aria-label="Quotes and reader question">\n'
        + "\n".join(quotes_html)
        + "\n"
        f'      <article class="reader-question" id="reader-question" '
        f'data-correct-feedback="{_esc(mcq["correct_feedback"])}" '
        f'data-incorrect-feedback="{_esc(mcq["incorrect_feedback"])}">\n'
        f'        <span class="tag">Reader question</span><p>{_esc(mcq["question"])}</p>\n'
        '        <fieldset class="mcq" aria-describedby="answer-feedback"><legend class="sr-only">Choose one answer</legend>\n'
        f"{mcq_buttons}\n"
        '        </fieldset><p class="answer-feedback" id="answer-feedback" role="status" aria-live="polite">Choose an answer to see feedback.</p>\n'
        "      </article>\n"
        "    </section>\n"
        f'    <aside class="community"><div><strong>From the developer community</strong><p>{_esc(comm["description"])}</p></div>'
        f'<a href="{_esc(comm["link_url"])}">{_esc(comm["link_text"])}</a></aside>\n'
    )


def render_index_html(existing_html: str, brief: Dict[str, Any], edition_date: dt.date) -> str:
    """Update index.html editorial body, static issuebar fallback, and dynamic MCQ feedback."""
    issue_num = max(1, (edition_date - ISSUE_START_DATE).days + 1)
    next_date = edition_date + dt.timedelta(days=1)
    date_label = edition_date.strftime("%a, %b %d, %Y")
    next_label = next_date.strftime("%a, %B %d, %Y")

    updated = re.sub(
        r'<div class="issuebar">.*?</div>',
        f'<div class="issuebar"><span><strong id="issue-number">ISSUE #{issue_num}</strong> '
        f'<time id="issue-date" datetime="{edition_date.isoformat()}">· {date_label}</time></span>'
        f'<span id="next-date">Next brief: {next_label}</span></div>',
        existing_html,
        count=1,
        flags=re.DOTALL,
    )

    body_block = _render_editorial_html(brief)
    replaced, count = re.subn(
        r'<article class="feature-story".*?</aside>',
        lambda _m: body_block.rstrip(),
        updated,
        count=1,
        flags=re.DOTALL,
    )
    if count != 1:
        raise ValueError("Could not locate feature-story..aside block in index.html")

    dynamic_feedback_block = (
        "      const rq = document.getElementById('reader-question');\n"
        "      feedback.textContent = isCorrect\n"
        "        ? (rq?.dataset.correctFeedback || 'Correct.')\n"
        "        : (rq?.dataset.incorrectFeedback || 'Not quite. Review today’s featured study and try again.');"
    )
    replaced = re.sub(
        r"(?:const rq = document\.getElementById\('reader-question'\);\s*)?"
        r"feedback\.textContent = isCorrect[\s\S]*?;",
        lambda _m: dynamic_feedback_block,
        replaced,
        count=1,
    )
    return replaced


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Update daily Data, at Scale newsletter.")
    parser.add_argument("--index-path", type=Path, default=DEFAULT_INDEX_PATH)
    parser.add_argument("--dry-run", action="store_true", help="Validate and render without writing index.html")
    parser.add_argument("--mock-arxiv", type=Path, default=None, help="Read arXiv Atom XML from local file")
    parser.add_argument("--mock-json", type=Path, default=None, help="Read brief JSON from local file")
    args = parser.parse_args(argv)

    ist_now = dt.datetime.now(IST_TZ)
    edition_date = ist_now.date()

    papers = (
        parse_arxiv_feed(args.mock_arxiv.read_text(encoding="utf-8"))
        if args.mock_arxiv
        else fetch_arxiv_papers()
    )
    if args.mock_json:
        brief = json.loads(args.mock_json.read_text(encoding="utf-8"))
        provider_used = "mock_json"
    else:
        brief, provider_used = generate_brief_json(papers, edition_date=edition_date)

    validated = validate_brief(brief, papers)
    existing_html = args.index_path.read_text(encoding="utf-8")
    rendered = render_index_html(existing_html, validated, edition_date=edition_date)

    if not args.dry_run:
        args.index_path.write_text(rendered, encoding="utf-8")

    print(
        json.dumps(
            {
                "status": "dry_run" if args.dry_run else "updated",
                "provider_used": provider_used,
                "edition_date": edition_date.isoformat(),
                "primary_paper_url": validated["primary_paper_url"],
                "title": validated["featured"]["title"],
                "bytes": len(rendered.encode("utf-8")),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
