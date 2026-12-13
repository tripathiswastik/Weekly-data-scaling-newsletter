"""Unit tests for Weekly-data-scaling-newsletter daily generator."""

from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import update_newsletter as un  # noqa: E402

SAMPLE_ATOM_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2612.01234v1</id>
    <published>2026-12-12T10:00:00Z</published>
    <title>Data Filtering vs. Pretraining Mixture Quality</title>
    <summary>We study scaling laws on filtered web corpora. Code: https://github.com/example/scaling-filter.</summary>
    <author><name>Ada Lovelace</name></author>
    <author><name>Alan Turing</name></author>
  </entry>
  <entry>
    <id>https://arxiv.org/abs/2612.05678v2</id>
    <published>2026-12-11T09:00:00Z</published>
    <title>Repetition Thresholds in Compute-Optimal Pretraining</title>
    <summary>Evaluating repeated epochs under fixed FLOP budgets.</summary>
    <author><name>Grace Hopper</name></author>
  </entry>
</feed>
"""


def _valid_brief() -> dict:
    return {
        "primary_paper_url": "https://arxiv.org/abs/2612.01234",
        "featured": {
            "tag": "Today’s feature · scaling laws",
            "title": "Quality filtering shifts compute-optimal data ratios",
            "dek": "A new study measures when strict filtering beats raw token volume.",
            "lead_paragraph": "Teams often assume more tokens always win under fixed compute.",
            "sections": [
                {"heading": "Controlled filtering setup", "paragraphs": ["Authors test five filter tiers."]},
                {"heading": "What the result does—and does not—say", "paragraphs": ["Evidence: Quality beat raw volume."]},
            ],
            "takeaways": [{"bold": "Filter early.", "text": "Deduplication cuts wasted FLOPs."}],
            "close": "Measure held-out loss per FLOP before scaling corpus size.",
        },
        "supporting_cards": [
            {
                "style": "small",
                "kicker": "01 / DATA QUALITY",
                "title": "Deduplication lowered loss",
                "body": "Removing near-duplicates improved downstream accuracy.",
                "why": "Fewer wasted gradient steps.",
                "link_text": "Read primary paper ↗",
                "link_url": "https://arxiv.org/abs/2612.01234v1",
            },
            {
                "style": "small",
                "kicker": "02 / REPETITION",
                "title": "Epoch caps matter",
                "body": "Repeating tokens past four epochs showed diminishing returns.",
                "why": "Fresh diversity preserves generalization.",
                "link_text": "Read second study ↗",
                "link_url": "https://arxiv.org/abs/2612.05678",
            },
            {
                "style": "wide",
                "kicker": "After review · what to validate",
                "title": "Audit downstream evals",
                "body": "Check targeted benchmarks after each mixture change.",
                "why": "Aggregate loss hides domain regressions.",
                "link_text": "",
                "link_url": "",
            },
        ],
        "quotes": [
            {
                "tag": "Quote 01 · arXiv brief",
                "quote": "strict filtering beats raw token volume",
                "citation": "Lovelace & Turing, Data Filtering vs. Pretraining Mixture Quality",
                "paper_url": "https://arxiv.org/abs/2612.01234",
                "why": "Quality shifts the scaling exponent.",
            },
            {
                "tag": "Quote 02 · arXiv brief",
                "quote": "repeated epochs saturate past four passes",
                "citation": "Hopper, Repetition Thresholds",
                "paper_url": "https://arxiv.org/abs/2612.05678",
                "why": "Helps size pretraining pools.",
            },
        ],
        "mcq": {
            "question": "When did quality filtering outperform raw token volume?",
            "options": ["A. Only on toy runs.", "B. Under fixed FLOP budgets.", "C. Never."],
            "correct_index": 1,
            "correct_feedback": "Correct. Fixed compute budgets reward higher token quality.",
            "incorrect_feedback": "Not quite. The advantage held under fixed FLOP budgets.",
        },
        "community": {
            "description": "Inspect the authors' open repository for filtering scripts.",
            "link_text": "Explore the code ↗",
            "link_url": "https://github.com/example/scaling-filter",
        },
    }


class NewsletterTests(unittest.TestCase):
    def test_parse_arxiv_feed_and_grounding_validation(self) -> None:
        papers = un.parse_arxiv_feed(SAMPLE_ATOM_XML)
        self.assertEqual(len(papers), 2)
        self.assertEqual(papers[0]["url"], "https://arxiv.org/abs/2612.01234")
        self.assertIn("https://github.com/example/scaling-filter", papers[0]["code_urls"])

        validated = un.validate_brief(_valid_brief(), papers)
        self.assertEqual(validated["supporting_cards"][0]["link_url"], "https://arxiv.org/abs/2612.01234")

        bad = _valid_brief()
        bad["primary_paper_url"] = "https://arxiv.org/abs/9999.99999"
        with self.assertRaises(ValueError):
            un.validate_brief(bad, papers)

    def test_generate_brief_json_falls_back_from_gemini_to_groq(self) -> None:
        papers = un.parse_arxiv_feed(SAMPLE_ATOM_XML)

        def fail_gemini(_prompt: str) -> dict:
            raise RuntimeError("429 quota")

        def ok_groq(_prompt: str) -> dict:
            return _valid_brief()

        brief, provider = un.generate_brief_json(
            papers,
            edition_date=dt.date(2026, 12, 13),
            env={},
            callers={"gemini": fail_gemini, "groq": ok_groq},
        )
        self.assertEqual(provider, "groq")
        self.assertEqual(brief["primary_paper_url"], "https://arxiv.org/abs/2612.01234")

    def test_render_index_html_and_dry_run_cli(self) -> None:
        index_path = Path(__file__).resolve().parents[1] / "index.html"
        original = index_path.read_text(encoding="utf-8")
        papers = un.parse_arxiv_feed(SAMPLE_ATOM_XML)
        brief = _valid_brief()
        brief["featured"]["title"] = "Filtering <script>alert(1)</script> & scaling"
        validated = un.validate_brief(brief, papers)

        rendered = un.render_index_html(original, validated, edition_date=dt.date(2026, 12, 13))
        self.assertIn("Filtering &lt;script&gt;alert(1)&lt;/script&gt; &amp; scaling", rendered)
        self.assertIn('data-correct-feedback="Correct. Fixed compute budgets reward higher token quality."', rendered)
        self.assertIn("<footer>", rendered)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            xml_file = tmp_dir / "arxiv.xml"
            json_file = tmp_dir / "brief.json"
            html_file = tmp_dir / "index.html"
            xml_file.write_text(SAMPLE_ATOM_XML, encoding="utf-8")
            json_file.write_text(json.dumps(_valid_brief()), encoding="utf-8")
            html_file.write_text(original, encoding="utf-8")

            rc = un.main(
                [
                    "--index-path",
                    str(html_file),
                    "--mock-arxiv",
                    str(xml_file),
                    "--mock-json",
                    str(json_file),
                    "--dry-run",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(html_file.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
